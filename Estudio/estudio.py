#!/usr/bin/env python3
"""Estudio: calendario de clases y agenda para KDE Plasma (Qt 6 / PySide6)."""

import calendar
import datetime as dt
import json
import os
import re
import sys
import threading
import urllib.error
import urllib.request

from PySide6.QtCore import QDate, QEasingCurve, QObject, QPropertyAnimation, QSize, Signal, Qt, QTime, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QKeySequence, QPalette, QShortcut
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox,
    QFormLayout, QFrame, QGraphicsOpacityEffect, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPushButton, QScrollArea,
    QStackedWidget, QTimeEdit, QToolButton, QVBoxLayout, QWidget,
)


# ---------- Lógica (antes en logica.py) ----------
SLOTS = [
    ("8:15", "9:10"),
    ("9:10", "10:05"),
    ("10:05", "11:00"),
    ("11:25", "12:20"),
    ("12:20", "13:15"),
    ("13:15", "14:10"),
]
RECREO_AFTER = 2  # tras la franja 3 va el recreo
DAYS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio",
         "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]  # lunes primero
TEMAS = ["trabajo", "examen", "tarea", "personal"]
MODES = ["dia", "mes", "anio"]

# Horario inicial según la foto (1IFCM01DA). Revísalo: la imagen es algo borrosa.
RA = ("Redes locales", "More. Mo, JoMa")
SO = ("Sistemas operativos monopuesto", "Torr. Ga, JoJe")
AO = ("Aplicaciones ofimáticas", "Gran. Gu, Ca")
SAI = ("Montaje y mantenimiento de equipos SAI2", "Herm. Ca, Ma")
IT = ("Itinerario personal para la empleabilidad I", "Alva. deDi, M.Be")
MO = ("Módulo profesional optativo", "Jime. Ca, Malo")

PLAN = {
    "Lunes": [RA, RA, SO, SO, AO, AO],
    "Martes": [IT, AO, SAI, SAI, RA, RA],
    "Miércoles": [AO, AO, SO, SO, SAI, SAI],
    "Jueves": [AO, AO, IT, IT, MO, MO],
    "Viernes": [SAI, SAI, RA, RA, RA, SO],
}

# Horas que continúan la hora anterior (bloques de dos o más horas).
CONT_MARKS = [("Lunes", 1), ("Lunes", 5), ("Martes", 5), ("Miércoles", 1), ("Miércoles", 5),
              ("Jueves", 1), ("Jueves", 5), ("Viernes", 1), ("Viernes", 4)]

_ISO_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _mark_joins(schedule):
    for day, slot in CONT_MARKS:
        cell = schedule[day][slot]
        if cell:
            cell["cont"] = True
    return schedule


def default_schedule():
    return _mark_joins({
        day: [{"name": n, "teacher": t, "room": "A33"} for n, t in PLAN[day]]
        for day in DAYS
    })


def migrate_v1(schedule):
    """Datos guardados por versiones anteriores: Viernes 12:20 pasa a Redes locales y se aplican los bloques."""
    fri = schedule.get("Viernes") or []
    if len(fri) > 4 and fri[4] and fri[4].get("name") == SO[0]:
        fri[4] = {"name": RA[0], "teacher": RA[1], "room": "A33"}
    return _mark_joins(schedule)


def blocks(day_cells):
    """Agrupa las horas de un día en bloques: lista de (inicio, nº de horas, celda)."""
    out = []
    i, n = 0, len(day_cells)
    while i < n:
        cell = day_cells[i]
        span, j = 1, i + 1
        if cell is not None:
            while j < n and day_cells[j] is not None and day_cells[j].get("cont"):
                span += 1
                j += 1
        out.append((i, span, cell))
        i = j
    return out


def parse_iso(s):
    m = _ISO_RE.match(s or "")
    if not m:
        return None
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def parse_time(s):
    return s if _TIME_RE.match(s or "") else None


def add_days(d, n):
    return d + dt.timedelta(days=n)


def add_months(d, n):
    total = d.year * 12 + (d.month - 1) + n
    y, m = divmod(total, 12)
    m += 1
    return dt.date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def month_grid(y, m):
    """Semanas del mes, lunes primero. 0 = hueco."""
    return calendar.Calendar(firstweekday=0).monthdayscalendar(y, m)


def title_for(mode, d):
    cap = lambda s: s[:1].upper() + s[1:]
    if mode == "dia":
        return f"{cap(DIAS[d.weekday()])} {d.day} de {MESES[d.month - 1]} de {d.year}"
    if mode == "mes":
        return f"{cap(MESES[d.month - 1])} {d.year}"
    return str(d.year)


def subjects_of(schedule):
    names = set()
    for day in DAYS:
        for c in schedule.get(day, []):
            if c and c.get("name"):
                names.add(c["name"])
    return sorted(names)


def events_on(events, iso_str):
    evs = [e for e in events if e.get("date") == iso_str]
    return sorted(evs, key=lambda e: (e.get("time") or "99:99", e.get("title", "")))


def count_in_month(events, y, m):
    prefix = f"{y:04d}-{m:02d}"  # m de 1 a 12
    return sum(1 for e in events if (e.get("date") or "").startswith(prefix))


def next_id(events):
    return max((e.get("id", 0) for e in events), default=0) + 1


def validate_event(data):
    """Devuelve (ok, error, valor)."""
    title = (data.get("title") or "").strip()
    if not title:
        return False, "Escribe un título.", None
    date = parse_iso((data.get("date") or "").strip())
    if date is None:
        return False, "La fecha no es válida.", None
    raw_time = (data.get("time") or "").strip()
    if raw_time and parse_time(raw_time) is None:
        return False, "La hora debe tener el formato HH:MM.", None
    return True, "", {
        "title": title,
        "date": date.isoformat(),
        "time": raw_time,
        "category": data.get("category") or "",
        "tema": data.get("tema") or "",
    }


def _normalize_schedule(s):
    out = {}
    for day in DAYS:
        arr = s.get(day) if isinstance(s.get(day), list) else []
        slots = []
        for i in range(len(SLOTS)):
            c = arr[i] if i < len(arr) else None
            if isinstance(c, dict) and c.get("name"):
                slots.append({"name": c["name"], "teacher": c.get("teacher", ""),
                              "room": c.get("room", ""), "cont": bool(c.get("cont"))})
            else:
                slots.append(None)
        out[day] = slots
    return out


def parse_data(text):
    """Lee el JSON guardado. Acepta el formato actual y el antiguo (solo horario).
    Devuelve {'schedule': ..., 'events': ...} o None si no es válido."""
    try:
        raw = json.loads(text)
    except (ValueError, TypeError):
        return None
    if not isinstance(raw, dict):
        return None
    version = raw.get("version", 1)
    if not isinstance(version, int):
        version = 1
    if "schedule" in raw:
        events = raw.get("events") if isinstance(raw.get("events"), list) else []
        schedule = _normalize_schedule(raw.get("schedule") or {})
    elif any(d in raw for d in DAYS):
        schedule, events = _normalize_schedule(raw), []
    else:
        return None
    if version < 2:
        schedule = migrate_v1(schedule)
    return {"schedule": schedule, "events": events}


def serialize(schedule, events):
    return json.dumps({"version": 2, "schedule": schedule, "events": events}, ensure_ascii=False, indent=2)


def pendientes_por_asignatura(events, hoy):
    """Eventos desde hoy en adelante, agrupados por asignatura.
    Devuelve una lista de (asignatura, [eventos]); «Sin asignatura» va al final."""
    hoy_iso = hoy.isoformat()
    grupos = {}
    for e in events:
        fecha = e.get("date") or ""
        if fecha < hoy_iso:
            continue
        grupos.setdefault(e.get("category") or "Sin asignatura", []).append(e)
    orden = sorted(grupos.items(), key=lambda kv: (kv[0] == "Sin asignatura", kv[0].lower()))
    return [
        (nombre, sorted(evs, key=lambda e: (e.get("date") or "", e.get("time") or "99:99", e.get("title") or "")))
        for nombre, evs in orden
    ]

# ---------- Conexión con Supabase (antes en nube.py) ----------
SUPABASE_URL = "https://ppfbcjonrpjemkdrmwjy.supabase.co"
PUBLISHABLE_KEY = "sb_publishable_bR4hGoigoU9wyK5ZT9ziNA_UBnSdjbp"
TABLE = "eventos_globales"
TIMEOUT = 10


class NubeError(Exception):
    def __init__(self, mensaje, status=None):
        super().__init__(mensaje)
        self.status = status


def _request(method, url, body=None, token=None, headers=None):
    h = {"apikey": PUBLISHABLE_KEY, "Content-Type": "application/json"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    h.update(headers or {})
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as err:
        detalle = err.read().decode("utf-8", "replace")
        raise NubeError(f"Error {err.code}: {detalle[:200]}", err.code) from None
    except OSError as err:
        raise NubeError(f"Sin conexión con el servidor de eventos ({err}).") from None
    return json.loads(raw) if raw else None


def login(email, password, base=SUPABASE_URL):
    """Devuelve el token de sesión del administrador."""
    try:
        res = _request("POST", f"{base}/auth/v1/token?grant_type=password",
                       {"email": email, "password": password})
    except NubeError as err:
        if err.status in (400, 422) or "Invalid login" in str(err):
            raise NubeError("Correo o contraseña incorrectos.", err.status) from None
        raise
    return res["access_token"]


def _to_evento(r):
    return {
        "id": r.get("id"),
        "title": r.get("titulo", ""),
        "date": r.get("fecha", ""),
        "time": r.get("hora") or "",
        "category": r.get("categoria") or "",
        "tema": r.get("tema") or "",
        "global": True,
    }


def fetch_globales(base=SUPABASE_URL):
    url = f"{base}/rest/v1/{TABLE}?select=id,titulo,fecha,hora,categoria,tema&order=fecha.asc"
    rows = _request("GET", url) or []
    return [_to_evento(r) for r in rows]


def insert_global(token, evento, base=SUPABASE_URL):
    body = {
        "titulo": evento["title"],
        "fecha": evento["date"],
        "hora": evento["time"] or None,
        "categoria": evento["category"] or None,
        "tema": evento["tema"] or None,
    }
    try:
        _request("POST", f"{base}/rest/v1/{TABLE}", body, token=token,
                 headers={"Prefer": "return=minimal"})
    except NubeError as err:
        if err.status in (401, 403):
            raise NubeError("Tu sesión ha caducado. Vuelve a entrar para añadir el evento.",
                            err.status) from None
        raise

# ---------- Interfaz ----------
APP_ID = "org.estudio.Estudio"
ANIM_MS = 220

STYLE = """
QWidget#sidebar { background: #0b0b0b; border-right: 1px solid #2a2a2a; }
QPushButton#nav { background: transparent; border: none; text-align: left; padding: 10px 14px;
                  color: #8a8a8a; border-radius: 10px; min-height: 20px; }
QPushButton#nav:hover { background: #1a1a1a; color: #ffffff; }
QPushButton#nav:checked { background: #2e2e2e; color: #ffffff; }

QPushButton { background: #0b0b0b; border: 1px solid #2a2a2a; border-radius: 10px;
              padding: 6px 14px; color: #ffffff; }
QPushButton:hover { background: #1c1c1c; border-color: rgba(255, 255, 255, 0.4); }
QPushButton:pressed { background: #2e2e2e; }
QPushButton:checked { background: #2e2e2e; border-color: #ffffff; }
QPushButton#primary { background: #ffffff; color: #000000; border: none; font-weight: 600; }
QPushButton#primary:hover { background: #dddddd; }
QPushButton#danger { color: #ff8a8a; }

QToolButton { background: #0b0b0b; border: 1px solid #2a2a2a; border-radius: 10px; padding: 6px; }
QToolButton:hover { background: #1c1c1c; border-color: rgba(255, 255, 255, 0.4); }

QFrame#cell { background: #0b0b0b; border: 1px solid #2a2a2a; border-radius: 12px; }
QFrame#cell:hover { background: #181818; border-color: rgba(255, 255, 255, 0.4); }
QFrame#cell[state="used"] { background: #161616; border-left: 3px solid #ffffff; }
QFrame#cell[state="today"] { border-color: rgba(255, 255, 255, 0.6); }
QFrame#cell[state="sel"] { border: 1px solid #ffffff; }

QLabel#muted { color: #8a8a8a; }
QLabel#title { font-size: 16pt; font-weight: 600; }
QLabel#error { color: #ff8a8a; }
QLabel#empty { color: #8a8a8a; font-size: 11pt; }

QLineEdit, QComboBox, QDateEdit, QTimeEdit {
    background: #161616; border: 1px solid #2a2a2a; border-radius: 8px; padding: 6px 8px; color: #ffffff;
}
QComboBox QAbstractItemView { background: #161616; color: #ffffff; selection-background-color: #2e2e2e; }

QListWidget#events { background: #0b0b0b; border: 1px solid #2a2a2a; border-radius: 12px; padding: 6px; }
QListWidget#events::item { padding: 10px; border-radius: 8px; }
QListWidget#events::item:hover { background: #161616; }
QListWidget#events::item:selected { background: #222222; color: #ffffff; }

QScrollArea { border: none; background: transparent; }

QWidget#frame { background: #000000; border: 1px solid #1f1f1f; border-radius: 14px; }
QWidget#titlebar { background: #000000; border-bottom: 1px solid #1a1a1a; }
QLabel#appname { color: #8a8a8a; font-size: 9pt; font-weight: 600; letter-spacing: 1px; }
QPushButton#winbtn { background: transparent; border: none; border-radius: 8px;
                     min-width: 34px; max-width: 34px; min-height: 26px; max-height: 26px;
                     padding: 0; color: #8a8a8a; font-size: 11pt; }
QPushButton#winbtn:hover { background: #1c1c1c; color: #ffffff; }
QPushButton#winbtn[close="true"]:hover { background: #3a1818; color: #ff8a8a; }
QLabel#brand { font-size: 15pt; font-weight: 700; padding: 6px 14px 0 14px; }
QLabel#brandsub { color: #6f6f6f; font-size: 8pt; padding: 0 14px 10px 14px; }
QLabel#subtitle { color: #8a8a8a; font-size: 10pt; }

QFrame#card { background: #0b0b0b; border: 1px solid #2a2a2a; border-radius: 14px; }
QFrame#pend { background: #161616; border-radius: 10px; }
QLabel { background: transparent; }
"""


def make_palette():
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor("#000000"))
    pal.setColor(QPalette.ColorRole.WindowText, QColor("#ffffff"))
    pal.setColor(QPalette.ColorRole.Base, QColor("#0b0b0b"))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#161616"))
    pal.setColor(QPalette.ColorRole.Text, QColor("#ffffff"))
    pal.setColor(QPalette.ColorRole.Button, QColor("#0b0b0b"))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor("#ffffff"))
    pal.setColor(QPalette.ColorRole.Highlight, QColor("#2e2e2e"))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    return pal


# ---------- Datos ----------
def data_dir():
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "estudio")


def data_file():
    return os.path.join(data_dir(), "estudio_horario.json")


class Store:
    def __init__(self):
        self.schedule = default_schedule()
        self.events = []
        try:
            with open(data_file(), encoding="utf-8") as f:
                parsed = parse_data(f.read())
            if parsed:
                self.schedule, self.events = parsed["schedule"], parsed["events"]
        except OSError:
            pass  # primera ejecución

    def save(self):
        try:
            os.makedirs(data_dir(), exist_ok=True)
            tmp = data_file() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(serialize(self.schedule, self.events))
            os.replace(tmp, data_file())
        except OSError as err:
            print(f"No se pudieron guardar los datos: {err}", file=sys.stderr)


# ---------- Animación ----------
def fade_in(widget, ms=ANIM_MS):
    effect = QGraphicsOpacityEffect(widget)
    widget.setGraphicsEffect(effect)
    anim = QPropertyAnimation(effect, b"opacity", widget)
    anim.setDuration(ms)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.setEasingCurve(QEasingCurve.Type.OutCubic)
    anim.finished.connect(lambda: widget.setGraphicsEffect(None))
    widget._fade = anim  # mantener viva la animación
    anim.start()


def clear_layout(layout):
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None:
            w.deleteLater()


# ---------- Widgets ----------
class Clickable(QFrame):
    clicked = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("cell")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_state(self, state):
        self.setProperty("state", state)
        self.style().unpolish(self)
        self.style().polish(self)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


def muted(text):
    lbl = QLabel(text)
    lbl.setObjectName("muted")
    return lbl


# ---------- Diálogos ----------
class ClassDialog(QDialog):
    def __init__(self, parent, store, day, slot):
        super().__init__(parent)
        self.store, self.day, self.slot = store, day, slot
        cur = store.schedule[day][slot]
        self.setWindowTitle(f"{day} · {SLOTS[slot][0]} – {SLOTS[slot][1]}")
        self.setMinimumWidth(400)

        self.name = QLineEdit(cur["name"] if cur else "")
        self.teacher = QLineEdit(cur["teacher"] if cur else "")
        self.room = QLineEdit(cur["room"] if cur else "")

        form = QFormLayout()
        form.addRow("Asignatura", self.name)
        form.addRow("Profesor/a", self.teacher)
        form.addRow("Aula", self.room)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setObjectName("primary")
        buttons.accepted.connect(self.on_save)
        buttons.rejected.connect(self.reject)

        bottom = QHBoxLayout()
        if cur:
            clear = QPushButton("Borrar clase")
            clear.setObjectName("danger")
            clear.clicked.connect(self.on_clear)
            bottom.addWidget(clear)
        bottom.addStretch(1)
        bottom.addWidget(buttons)

        root = QVBoxLayout(self)
        root.addLayout(form)
        root.addLayout(bottom)

    def on_save(self):
        name = self.name.text().strip()
        cur = self.store.schedule[self.day][self.slot]
        self.store.schedule[self.day][self.slot] = (
            {"name": name, "teacher": self.teacher.text().strip(), "room": self.room.text().strip(),
             "cont": bool(cur and cur.get("cont"))}
            if name else None)
        self.accept()

    def on_clear(self):
        self.store.schedule[self.day][self.slot] = None
        self.accept()


class EventDialog(QDialog):
    def __init__(self, parent, store, event, default_date, save_remote=None):
        super().__init__(parent)
        self.store, self.event = store, event
        self.save_remote = save_remote
        if save_remote is not None:
            self.setWindowTitle("Añadir evento global")
        else:
            self.setWindowTitle("Editar evento" if event else "Nuevo evento")
        self.setMinimumWidth(440)

        self.title_edit = QLineEdit(event.get("title", "") if event else "")

        base = parse_iso(event.get("date")) if event else None
        base = base or default_date
        self.date_edit = QDateEdit()
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("yyyy-MM-dd")
        self.date_edit.setDate(QDate(base.year, base.month, base.day))

        self.time_check = QCheckBox("Hora")
        self.time_edit = QTimeEdit()
        self.time_edit.setDisplayFormat("HH:mm")
        t = event.get("time") if event else ""
        if t:
            hh, mm = t.split(":")
            self.time_edit.setTime(QTime(int(hh), int(mm)))
            self.time_check.setChecked(True)
        else:
            self.time_edit.setTime(QTime(9, 0))
        self.time_edit.setEnabled(self.time_check.isChecked())
        self.time_check.toggled.connect(self.time_edit.setEnabled)
        time_row = QHBoxLayout()
        time_row.addWidget(self.time_check)
        time_row.addWidget(self.time_edit)
        time_row.addStretch(1)

        self.cat_box = QComboBox()
        cats = ["Sin categoría"] + subjects_of(store.schedule)
        current = event.get("category", "") if event else ""
        if current and current not in cats:
            cats.append(current)
        self.cat_box.addItems(cats)
        self.cat_box.setCurrentIndex(cats.index(current) if current in cats else 0)

        self.tema_box = QComboBox()
        temas = ["Sin tema"] + TEMAS
        current_t = event.get("tema", "") if event else ""
        if current_t and current_t not in temas:
            temas.append(current_t)
        self.tema_box.addItems(temas)
        self.tema_box.setCurrentIndex(temas.index(current_t) if current_t in temas else 0)

        form = QFormLayout()
        form.addRow("Título", self.title_edit)
        form.addRow("Fecha", self.date_edit)
        form.addRow("Hora", time_row)
        form.addRow("Categoría", self.cat_box)
        form.addRow("Tema", self.tema_box)

        self.error = QLabel("")
        self.error.setObjectName("error")
        self.error.setWordWrap(True)
        self.error.hide()

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setObjectName("primary")
        buttons.accepted.connect(self.on_save)
        buttons.rejected.connect(self.reject)

        bottom = QHBoxLayout()
        if event:
            delete = QPushButton("Eliminar")
            delete.setObjectName("danger")
            delete.clicked.connect(self.on_delete)
            bottom.addWidget(delete)
        bottom.addStretch(1)
        bottom.addWidget(buttons)

        root = QVBoxLayout(self)
        root.addLayout(form)
        root.addWidget(self.error)
        root.addLayout(bottom)

    def on_save(self):
        qd = self.date_edit.date()
        ok, err, value = validate_event({
            "title": self.title_edit.text(),
            "date": f"{qd.year():04d}-{qd.month():02d}-{qd.day():02d}",
            "time": self.time_edit.time().toString("HH:mm") if self.time_check.isChecked() else "",
            "category": "" if self.cat_box.currentIndex() == 0 else self.cat_box.currentText(),
            "tema": "" if self.tema_box.currentIndex() == 0 else self.tema_box.currentText(),
        })
        if not ok:
            self.error.setText(err)
            self.error.show()
            return
        if self.save_remote is not None:
            try:
                self.save_remote(value)
            except NubeError as err:
                self.error.setText(str(err))
                self.error.show()
                return
        elif self.event is not None:
            self.event.update(value)
        else:
            self.store.events.append({"id": next_id(self.store.events), **value})
        self.accept()

    def on_delete(self):
        self.store.events[:] = [e for e in self.store.events if e is not self.event]
        self.accept()


class LoginDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.token = None
        self.setWindowTitle("Añadir eventos globales")
        self.setMinimumWidth(400)

        intro = muted("Inicia sesión para publicar eventos que verán todos los alumnos.")
        intro.setWordWrap(True)
        self.email = QLineEdit()
        self.email.setPlaceholderText("correo")
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("contraseña")
        self.error = QLabel("")
        self.error.setObjectName("error")
        self.error.setWordWrap(True)
        self.error.hide()

        form = QFormLayout()
        form.addRow("Correo", self.email)
        form.addRow("Contraseña", self.password)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Entrar")
        buttons.button(QDialogButtonBox.StandardButton.Ok).setObjectName("primary")
        buttons.accepted.connect(self.on_login)
        buttons.rejected.connect(self.reject)

        root = QVBoxLayout(self)
        root.addWidget(intro)
        root.addLayout(form)
        root.addWidget(self.error)
        root.addWidget(buttons)

    def on_login(self):
        try:
            self.token = login(self.email.text().strip(), self.password.text())
        except NubeError as err:
            self.error.setText(str(err))
            self.error.show()
            return
        self.accept()


class GlobalSync(QObject):
    """Descarga los eventos globales en segundo plano y avisa a la ventana."""
    loaded = Signal(list)
    failed = Signal(str)

    def refresh(self):
        threading.Thread(target=self._work, daemon=True).start()

    def _work(self):
        try:
            self.loaded.emit(fetch_globales())
        except NubeError as err:
            self.failed.emit(str(err))


# ---------- Vistas ----------
class ScheduleView(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(0, 0, 0, 0)
        self.refresh()

    def refresh(self):
        clear_layout(self.root)
        grid = QGridLayout()
        grid.setSpacing(8)
        for c, day in enumerate(DAYS):
            head = QLabel(day)
            head.setObjectName("muted")
            grid.addWidget(head, 0, c + 1)

        # Fila de cada franja (la fila del recreo queda entre las franjas 3 y 4)
        row_of = {}
        row = 1
        for i in range(len(SLOTS)):
            row_of[i] = row
            row += 1
            if i == RECREO_AFTER:
                row += 1

        for i, (start, end) in enumerate(SLOTS):
            grid.addWidget(muted(f"{start}\n{end}"), row_of[i], 0)

        for c, day in enumerate(DAYS):
            for start, span, cls in blocks(self.win.store.schedule[day]):
                r0 = row_of[start]
                r1 = row_of[start + span - 1]
                cell = self._cell(cls)
                cell.clicked.connect(lambda d=day, s=start: self.win.edit_class(d, s))
                grid.addWidget(cell, r0, c + 1, r1 - r0 + 1, 1)

        rec = muted("RECREO")
        rec.setAlignment(Qt.AlignmentFlag.AlignCenter)
        grid.addWidget(rec, row_of[RECREO_AFTER] + 1, 0, 1, len(DAYS) + 1)

        for c in range(1, len(DAYS) + 1):
            grid.setColumnStretch(c, 1)

        body = QWidget()
        body.setLayout(grid)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        self.root.addWidget(scroll)

    def _cell(self, cls):
        cell = Clickable()
        cell.setMinimumHeight(74)
        lay = QVBoxLayout(cell)
        lay.setContentsMargins(12, 10, 12, 10)
        if cls:
            cell.set_state("used")
            name = QLabel(cls["name"])
            name.setWordWrap(True)
            name.setStyleSheet("font-weight: 600;")
            lay.addWidget(name)
            meta = " · ".join(x for x in (cls.get("teacher"), cls.get("room")) if x)
            if meta:
                lay.addWidget(muted(meta))
        lay.addStretch(1)
        return cell


class AgendaView(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.mode = "mes"
        self.sel = dt.date.today()
        self.today = dt.date.today()

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        bar = QHBoxLayout()
        prev = QToolButton()
        prev.setArrowType(Qt.ArrowType.LeftArrow)
        prev.clicked.connect(lambda: self.shift(-1))
        nxt = QToolButton()
        nxt.setArrowType(Qt.ArrowType.RightArrow)
        nxt.clicked.connect(lambda: self.shift(1))
        self.title = QLabel()
        self.title.setObjectName("title")
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)

        today_btn = QPushButton("Hoy")
        today_btn.clicked.connect(self.go_today)

        self.mode_btns = {}
        group = QButtonGroup(self)
        group.setExclusive(True)
        for key, text in (("dia", "Día"), ("mes", "Mes"), ("anio", "Año")):
            btn = QPushButton(text)
            btn.setCheckable(True)
            group.addButton(btn)
            btn.clicked.connect(lambda _checked=False, k=key: self.set_mode(k))
            self.mode_btns[key] = btn

        add = QPushButton("+ Evento")
        add.setObjectName("primary")
        add.clicked.connect(self._new_event)
        glob = QPushButton("Añadir eventos globales")
        glob.clicked.connect(self._new_global)

        bar.addWidget(prev)
        bar.addWidget(self.title, 1)
        bar.addWidget(nxt)
        bar.addSpacing(8)
        bar.addWidget(today_btn)
        for btn in self.mode_btns.values():
            bar.addWidget(btn)
        bar.addWidget(glob)
        bar.addWidget(add)
        root.addLayout(bar)

        self.body = QWidget()
        self.body_lay = QVBoxLayout(self.body)
        self.body_lay.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self.body, 1)
        self.render()

    def _new_event(self, *_):
        self.win.edit_event(None, self.sel)

    def _new_global(self, *_):
        self.win.add_global(self.sel)

    def shift(self, n):
        if self.mode == "dia":
            self.sel = add_days(self.sel, n)
        elif self.mode == "mes":
            self.sel = add_months(self.sel, n)
        else:
            self.sel = add_months(self.sel, 12 * n)
        self.render()

    def go_today(self):
        self.sel = dt.date.today()
        self.render()

    def set_mode(self, mode):
        self.mode = mode
        self.render()

    def pick_day(self, date):
        self.sel = date
        self.mode = "dia"
        self.render()

    def pick_month(self, year, month):
        self.sel = dt.date(year, month, 1)
        self.mode = "mes"
        self.render()

    def render(self):
        self.title.setText(title_for(self.mode, self.sel))
        for key, btn in self.mode_btns.items():
            btn.setChecked(key == self.mode)
        clear_layout(self.body_lay)
        builders = {"dia": self._day_body, "mes": self._month_body, "anio": self._year_body}
        content = builders[self.mode]()
        self.body_lay.addWidget(content)
        fade_in(content)

    def _day_body(self):
        evs = events_on(self.win.all_events(), self.sel.isoformat())
        box = QWidget()
        lay = QVBoxLayout(box)
        if not evs:
            empty = QLabel("Sin eventos este día.\nPulsa «+ Evento» para añadir uno.")
            empty.setObjectName("empty")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lay.addStretch(1)
            lay.addWidget(empty)
            lay.addStretch(1)
            return box

        lst = QListWidget()
        lst.setObjectName("events")
        for e in evs:
            meta = " · ".join(x for x in (e.get("category"), e.get("tema")) if x)
            text = f"{e.get('time') or 'Todo el día'}    {'◆ ' if e.get('global') else ''}{e.get('title', '')}"
            if meta:
                text += f"\n{meta.upper()}"
            lst.addItem(QListWidgetItem(text))
        lst.itemActivated.connect(lambda item: self.win.edit_event(evs[lst.row(item)], None))
        lay.addWidget(lst)
        return box

    def _month_body(self):
        y, m = self.sel.year, self.sel.month
        box = QWidget()
        grid = QGridLayout(box)
        grid.setSpacing(6)
        for c in range(7):
            head = muted(DIAS[c][:3].capitalize())
            head.setAlignment(Qt.AlignmentFlag.AlignCenter)
            grid.addWidget(head, 0, c)

        for r, week in enumerate(month_grid(y, m), start=1):
            for c, day in enumerate(week):
                if not day:
                    continue
                date = dt.date(y, m, day)
                evs = events_on(self.win.all_events(), date.isoformat())
                cell = Clickable()
                cell.setMinimumHeight(84)
                if date == self.sel:
                    cell.set_state("sel")
                elif evs:
                    cell.set_state("used")
                elif date == self.today:
                    cell.set_state("today")

                lay = QVBoxLayout(cell)
                lay.setContentsMargins(8, 6, 8, 6)
                lay.setSpacing(2)
                num = QLabel(str(day))
                num.setStyleSheet("font-weight: 600;")
                lay.addWidget(num)
                for e in evs[:2]:
                    text = f"{e.get('time') + ' ' if e.get('time') else ''}{'◆ ' if e.get('global') else ''}{e.get('title', '')}"
                    lbl = QLabel(text[:22])
                    lbl.setStyleSheet("font-size: 8pt;")
                    lay.addWidget(lbl)
                if len(evs) > 2:
                    lay.addWidget(muted(f"+{len(evs) - 2} más"))
                lay.addStretch(1)
                cell.clicked.connect(lambda d=date: self.pick_day(d))
                grid.addWidget(cell, r, c)
        return box

    def _year_body(self):
        y = self.sel.year
        box = QWidget()
        grid = QGridLayout(box)
        grid.setSpacing(12)
        for i in range(12):
            count = count_in_month(self.win.all_events(), y, i + 1)
            cell = Clickable()
            cell.setMinimumHeight(96)
            if count:
                cell.set_state("used")
            elif i == self.sel.month - 1:
                cell.set_state("sel")
            lay = QVBoxLayout(cell)
            name = QLabel(MESES[i].capitalize())
            name.setStyleSheet("font-size: 12pt; font-weight: 600;")
            lay.addWidget(name)
            lay.addWidget(muted(f"{count} evento{'s' if count != 1 else ''}"))
            lay.addStretch(1)
            cell.clicked.connect(lambda mm=i + 1: self.pick_month(y, mm))
            grid.addWidget(cell, i // 4, i % 4)
        return box


class PendientesView(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(0, 0, 0, 0)
        self.refresh()

    def refresh(self):
        clear_layout(self.root)
        grupos = pendientes_por_asignatura(self.win.all_events(), dt.date.today())
        if not grupos:
            empty = QLabel("No tienes nada pendiente.\nLos eventos de hoy en adelante aparecerán aquí, por asignatura.")
            empty.setObjectName("empty")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.root.addStretch(1)
            self.root.addWidget(empty)
            self.root.addStretch(1)
            return

        body = QWidget()
        grid = QGridLayout(body)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(14)
        for i, (asignatura, evs) in enumerate(grupos):
            grid.addWidget(self._card(asignatura, evs), i // 2, i % 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(len(grupos) // 2 + 1, 1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        self.root.addWidget(scroll)

    def _card(self, asignatura, evs):
        card = QFrame()
        card.setObjectName("card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        head = QLabel(asignatura)
        head.setStyleSheet("font-weight: 600; font-size: 12pt;")
        lay.addWidget(head)
        n = len(evs)
        lay.addWidget(muted(f"{n} pendiente{'s' if n != 1 else ''}"))
        for e in evs:
            lay.addWidget(self._row(e))
        lay.addStretch(1)
        return card

    def _row(self, e):
        row = QFrame()
        row.setObjectName("pend")
        lay = QVBoxLayout(row)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(2)
        d = dt.date.fromisoformat(e["date"])
        fecha = f"{d.day} {MESES[d.month - 1][:3]}"
        if e.get("time"):
            fecha += f" · {e['time']}"
        if e.get("tema"):
            fecha += f"   {e['tema'].upper()}"
        top = muted(fecha)
        top.setStyleSheet("font-size: 8pt;")
        title = QLabel(("◆ " if e.get("global") else "") + e.get("title", ""))
        title.setWordWrap(True)
        lay.addWidget(top)
        lay.addWidget(title)
        return row


# ---------- Ventana principal ----------
SECTIONS = [
    ("Calendario", "view-calendar-day"),
    ("Agenda", "view-calendar-list"),
    ("Pendientes", "view-task"),
]
SUBTITLES = [
    "Tu horario semanal. Pulsa una clase para editarla.",
    "Días, meses y eventos. Pulsa un día para ver sus detalles.",
    "Lo que tienes por delante, agrupado por asignatura.",
]


class TitleBar(QWidget):
    """Barra superior propia: arrastrar para mover, doble clic para maximizar y los botones de ventana."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setObjectName("titlebar")
        self.setFixedHeight(42)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 0, 10, 0)
        lay.setSpacing(4)

        name = QLabel("ESTUDIO")
        name.setObjectName("appname")
        lay.addWidget(name)
        lay.addStretch(1)

        self.btn_min = self._button("–", "Minimizar", win.showMinimized)
        self.btn_max = self._button("□", "Maximizar", self._toggle_max)
        self.btn_close = self._button("✕", "Cerrar", win.close)
        self.btn_close.setObjectName("winbtn")
        self.btn_close.setProperty("close", True)
        for b in (self.btn_min, self.btn_max, self.btn_close):
            lay.addWidget(b)

    def _button(self, text, tip, action):
        b = QPushButton(text)
        b.setObjectName("winbtn")
        b.setToolTip(tip)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.clicked.connect(action)
        return b

    def _toggle_max(self):
        if self.win.isMaximized():
            self.win.showNormal()
        else:
            self.win.showMaximized()
        self.btn_max.setText("❐" if self.win.isMaximized() else "□")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self.win.windowHandle()
            if handle is not None and hasattr(handle, "startSystemMove"):
                handle.startSystemMove()
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._toggle_max()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Estudio")
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self.resize(1120, 720)
        self.store = Store()
        self.globales = []
        self.token = None

        central = QWidget()
        row = QHBoxLayout(central)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)

        self.sidebar = QWidget()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(210)
        side_lay = QVBoxLayout(self.sidebar)
        side_lay.setContentsMargins(10, 18, 10, 18)
        side_lay.setSpacing(8)
        side_lay.setAlignment(Qt.AlignmentFlag.AlignTop)
        brand = QLabel("Estudio")
        brand.setObjectName("brand")
        brand_sub = QLabel("Clases, agenda y pendientes")
        brand_sub.setObjectName("brandsub")
        side_lay.addWidget(brand)
        side_lay.addWidget(brand_sub)
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons = []
        for i, (name, icon) in enumerate(SECTIONS):
            btn = QPushButton(QIcon.fromTheme(icon), name)
            btn.setObjectName("nav")
            btn.setCheckable(True)
            btn.setIconSize(QSize(18, 18))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, idx=i: self.show_section(idx))
            self.nav_group.addButton(btn)
            side_lay.addWidget(btn)
            self.nav_buttons.append(btn)

        self.schedule_view = ScheduleView(self)
        self.agenda_view = AgendaView(self)
        self.pages = QStackedWidget()
        self.pages.addWidget(self.schedule_view)
        self.pages.addWidget(self.agenda_view)
        self.pendientes_view = PendientesView(self)
        self.pages.addWidget(self.pendientes_view)

        self.heading = QLabel(SECTIONS[0][0])
        self.heading.setObjectName("title")
        self.subheading = QLabel(SUBTITLES[0])
        self.subheading.setObjectName("subtitle")
        content = QWidget()
        clay = QVBoxLayout(content)
        clay.setContentsMargins(36, 26, 36, 22)
        clay.setSpacing(4)
        clay.addWidget(self.heading)
        clay.addWidget(self.subheading)
        clay.addSpacing(18)
        clay.addWidget(self.pages, 1)

        row.addWidget(self.sidebar)
        row.addWidget(content, 1)
        # Marco redondeado con barra propia arriba (sustituye la barra de título del sistema)
        frame = QWidget()
        frame.setObjectName("frame")
        outer = QVBoxLayout(frame)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.titlebar = TitleBar(self)
        outer.addWidget(self.titlebar)
        outer.addWidget(central, 1)
        self.statusBar().setSizeGripEnabled(True)
        self.setCentralWidget(frame)

        self.show_section(0)

        self.sync = GlobalSync()
        self.sync.loaded.connect(self._on_globales)
        self.sync.failed.connect(self._on_sync_error)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.sync.refresh)
        self.timer.start(5 * 60 * 1000)
        self.sync.refresh()

        quit_sc = QShortcut(QKeySequence("Ctrl+Q"), self)
        quit_sc.activated.connect(self.close)

    def show_section(self, row):
        if row < 0:
            return
        self.nav_buttons[row].setChecked(True)
        self.pages.setCurrentIndex(row)
        self.heading.setText(SECTIONS[row][0])
        self.subheading.setText(SUBTITLES[row])
        fade_in(self.pages.currentWidget())

    def refresh(self):
        self.schedule_view.refresh()
        self.agenda_view.render()
        self.pendientes_view.refresh()

    def _run_dialog(self, make_dialog):
        try:
            dlg = make_dialog()
            dlg.exec()
            self.store.save()
            self.refresh()
        except Exception as err:  # no dejar que un fallo cierre la app en silencio
            import traceback
            traceback.print_exc()
            QMessageBox.critical(self, "Estudio", f"No se pudo completar la acción:\n{err}")

    def edit_class(self, day, slot):
        self._run_dialog(lambda: ClassDialog(self, self.store, day, slot))

    def all_events(self):
        return self.store.events + self.globales

    def _on_globales(self, rows):
        self.globales = rows
        self.refresh()

    def _on_sync_error(self, msg):
        self.statusBar().showMessage(msg, 8000)

    def _login(self):
        dlg = LoginDialog(self)
        dlg.exec()
        if dlg.token:
            self.token = dlg.token
            return True
        return False

    def add_global(self, default_date):
        if not self.token and not self._login():
            return

        def save_remote(value):
            try:
                insert_global(self.token, value)
            except NubeError as err:
                if err.status in (401, 403):
                    self.token = None
                raise

        base = default_date or self.agenda_view.sel
        self._run_dialog(lambda: EventDialog(self, self.store, None, base, save_remote=save_remote))
        self.sync.refresh()

    def edit_event(self, event, default_date):
        if event is not None and event.get("global"):
            QMessageBox.information(
                self, "Evento global",
                f"{event.get('title', '')}\n{event.get('date', '')} {event.get('time', '')}\n\n"
                "Los eventos globales solo se pueden cambiar desde la cuenta que los publica.")
            return
        base = default_date or self.agenda_view.sel
        self._run_dialog(lambda: EventDialog(self, self.store, event, base))


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Estudio")
    QGuiApplication.setDesktopFileName(APP_ID)  # KDE asocia la ventana con el lanzador
    app.setStyle("Fusion")
    app.setPalette(make_palette())
    app.setStyleSheet(STYLE)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
