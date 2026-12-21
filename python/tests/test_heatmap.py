from pulse.heatmap import HeatmapBook


def book_levels(mid, tick, wall_price=None, wall_size=50.0):
    bids = [(mid - tick * (i + 1), 1.0 + i * 0.1) for i in range(20)]
    asks = [(mid + tick * (i + 1), 1.0 + i * 0.1) for i in range(20)]
    if wall_price is not None:
        if wall_price < mid:
            bids[2] = (wall_price, wall_size)
            bids.sort(key=lambda x: -x[0])
        else:
            asks[2] = (wall_price, wall_size)
            asks.sort(key=lambda x: x[0])
    return bids, asks


def test_walls_found_near_mid():
    heap = HeatmapBook(tick_size=1.0)
    bids, asks = book_levels(100.0, 1.0, wall_price=102.0, wall_size=60.0)
    heap.add_snapshot(1000, bids, asks)
    walls = heap.walls(factor=4.0)
    assert len(walls) == 1
    wall = walls[0]
    assert wall["side"] == "ask" and wall["price"] == 102.0 and wall["size"] == 60.0
    assert wall["strength"] > 4


def test_grid_rows_and_columns():
    heap = HeatmapBook(tick_size=1.0)
    for i in range(5):
        bids, asks = book_levels(100.0 + i * 0.2, 1.0)
        heap.add_snapshot(1000 + i * 1000, bids, asks)
    # a wide band: this test book has a 2-point spread and 1-point level spacing
    grid = heap.grid(columns=10, levels=20, band_pct=0.12)
    assert len(grid["times"]) == 5
    assert len(grid["rows"]) == 20
    for row in grid["rows"]:
        assert len(row["bids"]) == 5 and len(row["asks"]) == 5
    assert grid["max"] > 0
    # every snapshot fills the band, even while price drifts
    active = [c for c in range(5) if any((r["bids"][c] + r["asks"][c]) > 0 for r in grid["rows"])]
    assert active == [0, 1, 2, 3, 4]
    prices = [r["price"] for r in grid["rows"]]
    assert prices == sorted(prices)
    # the band follows the last mid (100.8) with +/- 12%
    assert 89.0 < prices[0] < 100.0 < prices[-1] < 113.0
    # bids sit below the mid, asks above it
    bid_vol_first = sum(r["bids"][0] for r in grid["rows"] if r["price"] < 100.0)
    ask_vol_first = sum(r["asks"][0] for r in grid["rows"] if r["price"] > 100.0)
    assert bid_vol_first > 0 and ask_vol_first > 0


def test_empty_grid():
    heap = HeatmapBook(tick_size=0.5)
    assert heap.grid()["rows"] == [] and heap.walls() == []
