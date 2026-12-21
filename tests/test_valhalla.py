import asyncio

import httpx

from app.valhalla import ValhallaClient
from test_gpx import encode6


def test_trace_edges_attaches_coords():
    pts = [(52.0, 17.0), (52.1, 17.1), (52.2, 17.2)]

    def handler(request):
        return httpx.Response(200, json={
            "units": "kilometers", "shape": encode6(pts),
            "edges": [{"way_id": 1, "length": 1.0, "begin_shape_index": 0, "end_shape_index": 1},
                      {"way_id": 2, "length": 2.0, "begin_shape_index": 1, "end_shape_index": 2}]})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            return await ValhallaClient("http://v", http).trace_edges("abc", {})

    edges = asyncio.run(run())
    assert len(edges[0]["coords"]) == 2 and len(edges[1]["coords"]) == 2
    assert abs(edges[1]["coords"][1][0] - 52.2) < 1e-6
