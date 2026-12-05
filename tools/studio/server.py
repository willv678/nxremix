#!/usr/bin/env python3
"""NXRemix Studio: a local page for a recipe's textures, shader values and reports. It never starts a game.

    python3 tools/studio/server.py [--port 8765] [--game fire-emblem-three-houses] [--open]
                                   [--recipes DIR] [--work DIR] [--stage DIR]

Then open http://127.0.0.1:8765/. Standard library only; the page is plain HTML, CSS and JavaScript (tools/studio/static).
It listens on 127.0.0.1 only, answers only requests addressed to that name, and takes changes only as JSON from its own
page. What it reads and what it writes (always under the stage folder, default <work>/studio): tools/studio/model.py.

  GET    /api/games                          the recipes, with where their work folders are
  GET    /api/games/<g>/textures             ?class= &skip=true|false &q= &cache= &staged=true &folder= &maps=true|false
  GET    /api/games/<g>/textures/<hash>      one texture, with every cache that has maps for it
  GET    /api/games/<g>/thumb                ?hash= &kind=stock|albedo|normal|rough|height &cache= &size=   (a PNG)
  GET    /api/games/<g>/rules                the staged texture edits and their diff
  POST   /api/games/<g>/rules                {"hash": "...", "set": {"class": "ENV_PBR", "skip": true, "relief": 0.5}, "unset": ["normal_strength"]}
  DELETE /api/games/<g>/rules                ?hash= (one texture's edit; without it, all of them)
  GET    /api/games/<g>/shaders              sets, patches and every tunable with its value, default and slider range
  GET    /api/games/<g>/presets              exported presets
  POST   /api/games/<g>/presets              {"name": "warm", "set": "phase5", "changes": {"agx_hdr": {"NXR_AGX_EXPOSURE": "0.85"}}}
  POST   /api/games/<g>/replay               {"harness": "composite", "set": "phase5", "changes": {...}, "size": "1440p"}  (offline, tools/metal_replay)
                                             + "capture": "captures/x.png", "curve": "agx"|"linear" (agx_hdr, sun_post): on a captured frame
  GET    /api/games/<g>/captures             the PNG frames under <work>/captures
  GET    /api/games/<g>/reports              galleries, critic results, performance tables, replay results
  GET    /api/games/<g>/gpuprof              ?run=   per-pass GPU time of a run made with DM_NVN_GPUPROF
  GET    /api/games/<g>/file?path=           a file of the stage folder       GET /work/<g>/<path>   a file of the work folder
"""
import argparse, json, mimetypes, sys, threading, urllib.parse, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import model                                                      # noqa: E402
from model import StudioError                                      # noqa: E402

STATIC = HERE / 'static'
SERVED = {'.html', '.css', '.js', '.json', '.png', '.jpg', '.jpeg', '.webp', '.svg', '.txt', '.diff', '.yaml', '.md'}
MAX_BODY = 1 << 20


def flag(v):
    if v is None or v == '': return None
    if v.lower() in ('1', 'true', 'yes'): return True
    if v.lower() in ('0', 'false', 'no'): return False
    raise StudioError(f'expected true or false, got `{v}`')


def make_handler(studio):
    class Handler(BaseHTTPRequestHandler):
        server_version = 'NXRemixStudio/1'
        protocol_version = 'HTTP/1.1'

        def log_message(self, fmt, *args):
            if getattr(self.server, 'verbose', False): sys.stderr.write('%s %s\n' % (self.address_string(), fmt % args))

        # ---- replies ---------------------------------------------------------------------------------------------
        def send(self, status, body: bytes, ctype, cache=None):
            self.send_response(status)
            self.send_header('Content-Type', ctype); self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', cache or 'no-store'); self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            if self.command != 'HEAD': self.wfile.write(body)

        def json(self, obj, status=200):
            self.send(status, json.dumps(obj, default=str).encode(), 'application/json; charset=utf-8')

        def file(self, path: Path, cache=None):
            if path.suffix.lower() not in SERVED: raise StudioError(f'{path.suffix or "this kind of file"} is not served', 403)
            ctype = mimetypes.guess_type(path.name)[0] or 'text/plain'
            if ctype.startswith('text/') or ctype in ('application/json', 'application/javascript'): ctype += '; charset=utf-8'
            self.send(200, path.read_bytes(), ctype, cache)

        # ---- checks ----------------------------------------------------------------------------------------------
        def local(self):
            """Only a request addressed to this machine by a local name is answered (a page elsewhere cannot rebind to it)."""
            host = (self.headers.get('Host') or '').rsplit(':', 1)[0].strip('[]').lower()
            if host not in ('127.0.0.1', 'localhost', '::1'): raise StudioError('this server answers on 127.0.0.1 only', 403)

        def body(self) -> dict:
            origin = self.headers.get('Origin')
            if origin and urllib.parse.urlsplit(origin).netloc != self.headers.get('Host'): raise StudioError('changes are taken from the studio page only', 403)
            if (self.headers.get('Content-Type') or '').split(';')[0].strip() != 'application/json': raise StudioError('send JSON (Content-Type: application/json)', 415)
            n = int(self.headers.get('Content-Length') or 0)
            if n > MAX_BODY: raise StudioError('request too large', 413)
            try: data = json.loads(self.rfile.read(n) or b'{}')
            except ValueError: raise StudioError('the body is not JSON')
            if not isinstance(data, dict): raise StudioError('the body must be a JSON object')
            return data

        # ---- routing ---------------------------------------------------------------------------------------------
        def handle_any(self):
            try:
                self.local()
                u = urllib.parse.urlsplit(self.path)
                q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query, keep_blank_values=True).items()}
                parts = [urllib.parse.unquote(p) for p in u.path.split('/') if p]
                if any(p in ('.', '..') or '/' in p or '\\' in p or '\0' in p for p in parts): raise StudioError('bad path', 400)
                self.route(self.command if self.command != 'HEAD' else 'GET', parts, q)
            except StudioError as e:
                self.json({'error': str(e)}, e.status)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:                                             # a bug here must not take the server down
                self.json({'error': f'{type(e).__name__}: {e}'}, 500)

        do_GET = do_POST = do_DELETE = do_HEAD = handle_any

        def route(self, method, parts, q):
            if method == 'GET' and not parts: return self.file(STATIC / 'index.html')
            if method == 'GET' and parts[0] == 'static' and len(parts) == 2:
                f = STATIC / parts[1]
                if not f.is_file(): raise StudioError('not found', 404)
                return self.file(f)
            if method == 'GET' and parts[0] == 'work' and len(parts) >= 3:
                return self.file(studio.game(parts[1]).in_work('/'.join(parts[2:])), 'private, max-age=60')
            if parts[:2] == ['api', 'games']:
                if len(parts) == 2 and method == 'GET': return self.json({'games': studio.games()})
                if len(parts) >= 3: return self.game(method, studio.game(parts[2]), parts[3:], q)
            raise StudioError('not found', 404)

        def game(self, method, g, rest, q):
            what = rest[0] if rest else ''
            if method == 'GET':
                if not rest: return self.json(g.summary())
                if what == 'textures' and len(rest) == 1:
                    return self.json(g.textures(cls=q.get('class') or None, skip=flag(q.get('skip')), q=q.get('q') or None, cache=q.get('cache') or None,
                                                staged=flag(q.get('staged')), folder=q.get('folder') or None, has_maps=flag(q.get('maps'))))
                if what == 'textures' and len(rest) == 2: return self.json(g.texture(rest[1]))
                if what == 'thumb':
                    try: size = int(q.get('size') or 256)
                    except ValueError: raise StudioError('size: a number')
                    return self.file(g.thumb(q.get('hash'), q.get('kind') or 'stock', q.get('cache') or None, size), 'private, max-age=300')
                if what == 'rules': return self.json(g.staged_info())
                if what == 'shaders': return self.json(g.shaders())
                if what == 'presets': return self.json({'presets': g.presets()})
                if what == 'captures': return self.json({'captures': g.captures()})
                if what == 'reports': return self.json(g.reports(studio.docs))
                if what == 'gpuprof': return self.json(g.gpuprof(q.get('run')))
                if what == 'file': return self.file(g.stage_file(q.get('path') or ''))
            if method == 'POST':
                b = self.body()
                if what == 'rules': return self.json(g.edit_rule(b.get('hash'), b.get('set') or {}, b.get('unset') or []))
                if what == 'presets': return self.json(g.export_preset(b.get('name'), b.get('set'), b.get('changes') or {}), 201)
                if what == 'replay': return self.json(g.replay(b.get('harness'), b.get('set'), b.get('changes') or {}, b.get('size') or '1440p', b.get('capture') or None, b.get('curve') or 'agx'))
                if what == 'upscale-char':
                    return self.json(g.upscale_anime_char(
                        max_size=b.get('max_size', 2048), model=b.get('model', 'realesr-animevideov3'),
                        alpha_filter=b.get('alpha_filter', 'lanczos'), dry_run=bool(b.get('dry_run', False)),
                        force=bool(b.get('force', False)), limit=b.get('limit'), cache=b.get('cache')))
            if method == 'DELETE' and what == 'rules':
                origin = self.headers.get('Origin')
                if origin and urllib.parse.urlsplit(origin).netloc != self.headers.get('Host'): raise StudioError('changes are taken from the studio page only', 403)
                h = q.get('hash') or None
                if h is not None and not model.HASH.fullmatch(h): raise StudioError('hash: 16 hex digits')
                return self.json(g.revert_rule(h))
            raise StudioError('not found', 404)

    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], (ConnectionResetError, BrokenPipeError, TimeoutError)): return      # a browser dropping a kept-alive connection
        super().handle_error(request, client_address)

    def server_bind(self):
        # HTTPServer.server_bind looks the host name up (socket.getfqdn), which can take half a minute with no resolver
        # for 127.0.0.1. The name is not used: bind and name it directly.
        import socketserver
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[0], self.server_address[1]


def serve(studio, port=8765, host='127.0.0.1'):
    """-> a started-on-demand server (call serve_forever). Port 0 picks a free one (server.server_address[1])."""
    return Server((host, port), make_handler(studio))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--port', type=int, default=8765)
    ap.add_argument('--recipes', help='recipes folder (default: this repository\'s)')
    ap.add_argument('--work', help='work folder, for every game (default: each game.json `work`, or $NXREMIX_WORK)')
    ap.add_argument('--stage', help='where the studio writes (default: <work>/studio)')
    ap.add_argument('--game', help='open the page on this recipe')
    ap.add_argument('--open', action='store_true', help='open the page in the browser')
    ap.add_argument('--verbose', action='store_true', help='log requests')
    a = ap.parse_args(argv)
    studio = model.Studio(a.recipes, a.work, a.stage)
    if not studio.names(): print(f'no recipe (a folder with game.json) in {studio.recipes}', file=sys.stderr); return 1
    try: httpd = serve(studio, a.port)
    except OSError as e: print(f'cannot listen on 127.0.0.1:{a.port}: {e} (try --port)', file=sys.stderr); return 1
    httpd.verbose = a.verbose
    url = f'http://127.0.0.1:{httpd.server_address[1]}/' + (f'#game={a.game}' if a.game else '')
    print(f'NXRemix Studio: {url}   (ctrl-C stops it; it starts no game)', flush=True)
    for g in studio.games():
        print(f'  {g["name"]}: ' + (g.get('error') or f'work {g["work"]}{"" if g["work_found"] else " (not found)"}, writes to {g["stage"]}'), flush=True)
    if a.open: threading.Timer(0.3, webbrowser.open, [url]).start()
    try: httpd.serve_forever()
    except KeyboardInterrupt: print()
    finally: httpd.server_close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
