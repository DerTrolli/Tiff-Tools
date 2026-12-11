"""German strings for canvas.py, match_view.py, sheets_panel.py, imageitem.py and the core messages."""
from __future__ import annotations

DE = {
    # --- sheets_panel
    "Base": "Basis",
    "Other sheets are aligned to this one": "Andere Scans werden an diesen ausgerichtet",
    "Negative": "Negativ",
    "Rotated {deg}°": "{deg}° gedreht",
    "Show/hide": "Ein-/Ausblenden",
    "More": "Mehr",
    "Make base": "Als Basis festlegen",
    "Rotate 90° left": "90° nach links drehen",
    "Rotate 90° right": "90° nach rechts drehen",
    "Invert (negative film)": "Negativfilm (invertieren)",
    "Remove": "Entfernen",
    "{n} dpi": "{n} dpi",
    "B/W": "S/W",
    "Gray": "Grau",
    "Sheets": "Scans",
    "Add sheets… (Ctrl+O)": "Scans hinzufügen… (Strg+O)",
    "No sheets yet": "Noch keine Scans",
    "Add sheets…": "Scans hinzufügen…",
    "Top of the list is drawn on top.": "Der oberste Scan liegt ganz oben.",
    "Drop TIFF scans here": "TIFF-Scans hierher ziehen",
    "or": "oder",
    "Browse…": "Durchsuchen…",
    "TIFF · multi-page · CCITT G4 / LZW · black & white or grayscale":
        "TIFF · mehrseitig · CCITT G4 / LZW · Schwarzweiß oder Graustufen",
    # --- canvas
    "Zoom out": "Verkleinern",
    "Zoom in": "Vergrößern",
    "Fit to view (Ctrl+0)": "An Fenster anpassen (Strg+0)",
    "Actual size, 100 % (Ctrl+1)": "Originalgröße, 100 % (Strg+1)",
    "Click for 100 % (Ctrl+1)": "Klicken für 100 % (Strg+1)",
    "Move sheet – drag (Shift = straight)": "Scan verschieben – ziehen (Umschalt = gerade)",
    "Rotate sheet around the pivot – drag (Shift = fine)":
        "Scan um den Drehpunkt drehen – ziehen (Umschalt = fein)",
    "Set pivot – click (Alt+click in any tool)": "Drehpunkt setzen – klicken (Alt+Klick in jedem Werkzeug)",
    "Pan (or hold Space)": "Ansicht verschieben (oder Leertaste halten)",
    "Crop frame – drag the frame or its handles": "Zuschneiderahmen – Rahmen oder Griffe ziehen",
    "Straighten – click two points on a straight line": "Gerade ausrichten – zwei Punkte auf einer geraden Linie setzen",
    # --- match_view
    "Magnifier on/off": "Lupe ein/aus",
    "Target": "Ziel",
    "Moving": "Zu verschieben",
    # --- core, exact
    "Cancelled": "Abgebrochen",
}


PATTERNS = [
    # ---- fit verdicts / suggestions (align.fit_transform)
    (r"Excellent fit", "Sehr gute Übereinstimmung"),
    (r"Good fit", "Gute Übereinstimmung"),
    (r"Points disagree – check pair (\d+)", r"Punkte passen nicht zusammen – Punktpaar \1 prüfen"),
    (r"Bent to fit – local correction up to ([\d.]+) px", r"Angepasst – lokale Korrektur bis zu \1 px"),
    (r"large bend, check pair (\d+)", r"starke Verbiegung, Punktpaar \1 prüfen"),
    (r"Sections differ in size by ([\d.]+) % – try '\+ Size'",
     r"Größe weicht um \1 % ab – „Drehen + Verschieben + Skalieren“ versuchen"),
    (r"try 'Distortion'", "„Perspektive“ versuchen"),
    (r"try 'Flexible'", "„Verzug ausgleichen“ versuchen"),
    # ---- conditioning hints
    (r"Points are too close together – spread them out", "Punkte liegen zu nah beieinander – weiter auseinander setzen"),
    (r"Points lie almost on a line – spread them out", "Punkte liegen fast auf einer Linie – besser verteilen"),
    (r"Three points lie almost on a line – move one", "Drei Punkte liegen fast auf einer Linie – einen verschieben"),
    (r"Two points are almost on the same spot", "Zwei Punkte liegen fast an derselben Stelle"),
    # ---- automatic alignment
    (r"Aligned automatically – check the overlay", "Automatisch ausgerichtet – bitte Überlagerung prüfen"),
    (r"Couldn't find a reliable match – use Match points",
     "Keine zuverlässige Übereinstimmung gefunden – bitte Passpunkte setzen"),
    # ---- refine_flexible
    (r"Couldn't measure the distortion – keep the current alignment",
     "Verzerrung konnte nicht gemessen werden – bisherige Ausrichtung bleibt"),
    (r"The sheets don't overlap enough to measure distortion",
     "Die Scans überlappen zu wenig, um die Verzerrung zu messen"),
    (r"Not enough drawing detail in the overlap to measure distortion",
     "Zu wenig Zeichnungsdetail im Überlappungsbereich, um die Verzerrung zu messen"),
    (r"Couldn't find enough matching detail to measure distortion",
     "Zu wenige passende Details gefunden, um die Verzerrung zu messen"),
    (r"The matches don't agree – use Match points", "Die Treffer stimmen nicht überein – bitte Passpunkte setzen"),
    (r"No significant distortion found \(([\d.]+) px\) – nothing to correct",
     r"Keine nennenswerte Verzerrung gefunden (\1 px) – nichts zu korrigieren"),
    (r"Corrected distortion: ([\d.]+) px → ([\d.]+) px", r"Verzerrung korrigiert: \1 px → \2 px"),
    (r"^Cancelled$", "Abgebrochen"),
    # ---- ValueErrors (align)
    (r"unknown model '(.*?)'", r"Unbekanntes Verfahren „\1“"),
    (r"src and dst must have the same length", "Es müssen gleich viele Punkte in beiden Scans gesetzt sein"),
    (r"model '(.*?)' needs at least (\d+) point pairs", r"Dieses Verfahren braucht mindestens \2 Punktpaare"),
    # ---- imaging
    (r"File not found: (.+)", r"Datei nicht gefunden: \1"),
    (r"'(.+?)' is not a readable image file \((.*)\)\.", r"„\1“ ist keine lesbare Bilddatei (\2)."),
    (r"'(.+?)' could not be decoded \(page (\d+)\): ", r"„\1“ konnte nicht gelesen werden (Seite \2): "),
    (r"'(.+?)' could not be decoded: ", r"„\1“ konnte nicht gelesen werden: "),
    (r"Unsupported output format: (.+)", r"Nicht unterstütztes Ausgabeformat: \1"),
    (r"save_output expects a 2-D uint8 array", "Interner Fehler: Ausgabebild hat ein ungültiges Format"),
    # ---- decimal comma for numbers followed by a unit (must stay last)
    (r"(\d)\.(\d+)( px| %)", r"\1,\2\3"),
]
