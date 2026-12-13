"""Map of decoder position reports (#40): aircraft, ships, APRS stations... with tracks.

Offline by default: a latitude/longitude grid. OpenStreetMap tiles are shown
only when the user turned them on in Preferences (they are downloaded from
tile.openstreetmap.org, cached on disk and fetched at most a few at a time, as
the OSM tile usage policy asks).
"""

from __future__ import annotations

import math
import threading
import time
import urllib.request
from collections import OrderedDict
from pathlib import Path
from typing import Callable, Optional

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QImage
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from .. import lookups

TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
MAX_LABELS = 300
MAX_TILES = 40
KIND_COLOURS = {"aircraft": "#3fa7ff", "ship": "#3ecf6e", "station": "#ffb000", "vehicle": "#c678dd"}


def merc_y(lat: float) -> float:
    lat = max(-85.0, min(85.0, lat))
    return math.degrees(math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)))


def inv_merc(y: float) -> float:
    return math.degrees(2 * math.atan(math.exp(math.radians(y))) - math.pi / 2)


def tile_range(x0: float, x1: float, y0: float, y1: float, width_px: int) -> tuple[int, list[tuple[int, int]]]:
    """Zoom level and (x, y) tiles covering lon x0..x1 and mercator-degrees y0..y1."""
    span = max(1e-6, x1 - x0)
    z = int(max(1, min(17, math.floor(math.log2(360.0 * max(256, width_px) / 256 / span)))))
    n = 2 ** z

    def tx(lon):
        return int(min(n - 1, max(0, (lon + 180.0) / 360.0 * n)))

    def ty(my):
        return int(min(n - 1, max(0, (1 - math.radians(my) / math.pi) / 2 * n)))
    tiles = [(x, y) for x in range(tx(x0), tx(x1) + 1) for y in range(ty(y1), ty(y0) + 1)]
    return z, tiles[:MAX_TILES]


def tile_bounds(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    """lon0, lon1, merc_y top, merc_y bottom of a tile."""
    n = 2 ** z
    lon0, lon1 = x / n * 360 - 180, (x + 1) / n * 360 - 180
    top = math.degrees(math.pi * (1 - 2 * y / n))
    bottom = math.degrees(math.pi * (1 - 2 * (y + 1) / n))
    return lon0, lon1, top, bottom


class TileCache:
    """Fetches OSM tiles on one background thread, caches them on disk (7 days) and in memory."""

    def __init__(self, folder: Path, user_agent: str):
        self.folder = Path(folder)
        self.user_agent = user_agent
        self.mem: OrderedDict = OrderedDict()
        self._want: list[tuple[int, int, int]] = []
        self._lock = threading.Lock()
        self._busy = False
        self.ready: Callable[[], None] = lambda: None
        self.errors = 0

    def _path(self, z, x, y) -> Path:
        return self.folder / str(z) / str(x) / f"{y}.png"

    def get(self, z: int, x: int, y: int) -> Optional[QImage]:
        key = (z, x, y)
        if key in self.mem:
            self.mem.move_to_end(key)
            return self.mem[key]
        p = self._path(z, x, y)
        try:
            if p.exists() and time.time() - p.stat().st_mtime < 7 * 86400:
                img = QImage(str(p))
                if not img.isNull():
                    self._remember(key, img)
                    return img
        except OSError:
            pass
        with self._lock:
            if key not in self._want:
                self._want.append(key)
            if not self._busy and self.errors < 20:
                self._busy = True
                threading.Thread(target=self._fetch_loop, name="map-tiles", daemon=True).start()
        return None

    def _remember(self, key, img) -> None:
        self.mem[key] = img
        while len(self.mem) > 200:
            self.mem.popitem(last=False)

    def _fetch_loop(self) -> None:
        got = False
        while True:
            with self._lock:
                if not self._want:
                    self._busy = False
                    break
                z, x, y = self._want.pop()
                self._want = self._want[-MAX_TILES:]
            try:
                req = urllib.request.Request(TILE_URL.format(z=z, x=x, y=y), headers={"User-Agent": self.user_agent})
                with urllib.request.urlopen(req, timeout=10) as r:
                    if r.headers.get_content_type() != "image/png":
                        raise OSError("not a PNG")
                    data = r.read(512 * 1024)
                p = self._path(z, x, y)
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data)
                got = True
            except Exception:
                self.errors += 1
            time.sleep(0.1)
        if got:
            self.ready()


class MapPanel(QWidget):
    tilesReady = Signal()

    def __init__(self, positions: Callable[[], list], tiles_allowed: Callable[[], bool],
                 lookups_online: Callable[[], bool], cache_dir: Path, user_agent: str, parent=None):
        super().__init__(parent)
        self.positions = positions
        self.tiles_allowed = tiles_allowed
        self.lookups_online = lookups_online
        self.plot = pg.PlotWidget()
        self.plot.setAspectLocked(True)
        self.plot.showGrid(x=True, y=True, alpha=0.25)
        self.plot.setLabel("bottom", "Longitude °")
        self.plot.setLabel("left", "Latitude (Mercator)")
        self.plot.getAxis("left").tickStrings = lambda vals, s, sp: [f"{inv_merc(v):.2f}" for v in vals]
        self.scatter = pg.ScatterPlotItem(size=9, pen=pg.mkPen("k", width=0.5))
        self.scatter.setZValue(10)
        self.scatter.sigClicked.connect(self._clicked)
        self.plot.addItem(self.scatter)
        self._tracks: list = []
        self._labels: list = []
        self._tile_items: dict = {}
        self.tracks = QCheckBox("Tracks")
        self.tracks.setChecked(True)
        self.labels = QCheckBox("Labels")
        self.labels.setChecked(True)
        fit = QPushButton("Fit")
        fit.clicked.connect(self.fit)
        self.info = QLabel("No positions yet. Decoders that report positions (ADS-B, AIS, APRS...) "
                           "show up here.")
        self.info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.info.setWordWrap(True)
        top = QHBoxLayout()
        top.addWidget(self.tracks)
        top.addWidget(self.labels)
        top.addWidget(fit)
        top.addStretch(1)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.plot, 1)
        lay.addWidget(self.info)
        self.cache = TileCache(cache_dir, user_agent)
        self.cache.ready = self.tilesReady.emit
        self.tilesReady.connect(self._update_tiles)
        self.plot.sigRangeChanged.connect(lambda *_: self._tile_timer.start(300))
        self._tile_timer = QTimer(self, singleShot=True)
        self._tile_timer.timeout.connect(self._update_tiles)
        self._seq = -1
        self._fitted = False
        self._recs: list[dict] = []

    # ---------------------------------------------------------------- data
    def refresh(self, seq: int) -> None:
        if seq == self._seq:
            return
        self._seq = seq
        recs = sorted(self.positions(), key=lambda r: r.get("time", 0))
        self._recs = recs
        for it in self._tracks + self._labels:
            self.plot.removeItem(it)
        self._tracks, self._labels = [], []
        spots = []
        now = time.time()
        for r in recs:
            colour = KIND_COLOURS.get(str(r.get("kind", "")), "#e06c75")
            age = now - r.get("time", now)
            alpha = 255 if age < 120 else 120
            c = pg.mkColor(colour)
            c.setAlpha(alpha)
            spots.append({"pos": (r["lon"], merc_y(r["lat"])), "brush": pg.mkBrush(c), "data": r})
            if self.tracks.isChecked() and len(r.get("track", ())) > 1:
                tr = np.array([(lon, merc_y(lat)) for lat, lon, _ in r["track"]])
                item = pg.PlotCurveItem(tr[:, 0], tr[:, 1], pen=pg.mkPen(colour, width=1))
                self.plot.addItem(item)
                self._tracks.append(item)
        if self.labels.isChecked():
            for r in recs[-MAX_LABELS:]:
                t = pg.TextItem(str(r.get("label") or r.get("id")), color="w", anchor=(0, 1))
                t.setPos(r["lon"], merc_y(r["lat"]))
                self.plot.addItem(t)
                self._labels.append(t)
        self.scatter.setData(spots)
        self.info.setTextFormat(Qt.PlainText)
        self.info.setText(f"{len(recs)} position(s). Click a marker for details.")
        if recs and not self._fitted:
            self.fit()

    def fit(self) -> None:
        if not self._recs:
            return
        xs = [r["lon"] for r in self._recs]
        ys = [merc_y(r["lat"]) for r in self._recs]
        pad = max(0.05, (max(xs) - min(xs)) * 0.1, (max(ys) - min(ys)) * 0.1)
        self.plot.setRange(xRange=(min(xs) - pad, max(xs) + pad), yRange=(min(ys) - pad, max(ys) + pad))
        self._fitted = True

    def _clicked(self, _item, points, *_) -> None:
        if not len(points):
            return
        r = points[0].data()
        self.info.setTextFormat(Qt.PlainText)
        kind = str(r.get("kind", ""))
        where = lookups.describe(kind, str(r.get("id", "")))
        lines = [f"{r.get('source', '')}: {r.get('label') or r.get('id')}",
                 f"{r['lat']:.5f}, {r['lon']:.5f}" + (f"   {r['alt_m']:.0f} m" if r.get("alt_m") else ""),
                 where, str(r.get("info", ""))]
        self.info.setText("   ".join(x for x in lines if x))
        if self.lookups_online():
            url = lookups.web_url(kind, str(r.get("id", "")))
            if url:
                import html
                self.info.setTextFormat(Qt.RichText)
                self.info.setText(html.escape(self.info.text()) +
                                  f'   <a href="{html.escape(url, quote=True)}">Look up on the web</a>')
                self.info.setOpenExternalLinks(False)
                try:
                    self.info.linkActivated.disconnect()
                except (RuntimeError, TypeError):
                    pass
                self.info.linkActivated.connect(lambda u: QDesktopServices.openUrl(QUrl(u)))
                return
        self.info.setTextFormat(Qt.PlainText)

    # ---------------------------------------------------------------- tiles
    def _update_tiles(self) -> None:
        if not self.tiles_allowed() or not self.isVisible():
            for it in self._tile_items.values():
                self.plot.removeItem(it)
            self._tile_items.clear()
            return
        (x0, x1), (y0, y1) = self.plot.viewRange()
        z, tiles = tile_range(x0, x1, y0, y1, self.plot.width())
        keep = set()
        for x, y in tiles:
            key = (z, x, y)
            keep.add(key)
            if key in self._tile_items:
                continue
            img = self.cache.get(z, x, y)
            if img is None:
                continue
            arr = pg.imageToArray(img.convertToFormat(QImage.Format_RGBA8888), transpose=True)
            item = pg.ImageItem(arr[:, ::-1])
            lon0, lon1, top, bottom = tile_bounds(z, x, y)
            item.setRect(lon0, bottom, lon1 - lon0, top - bottom)
            item.setZValue(-10)
            self.plot.addItem(item)
            self._tile_items[key] = item
        for key in list(self._tile_items):
            if key not in keep:
                self.plot.removeItem(self._tile_items.pop(key))
