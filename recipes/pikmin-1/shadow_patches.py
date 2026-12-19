"""Pikmin 1 shadow patch stub (stock 512)."""
GROUPS = {'shadow': 'shadow map size (stock 512)'}
def state(data: bytes, table=None) -> dict: return {'shadow': 512}
def plan(data: bytes, size: int = 512, table=None) -> list: return []
