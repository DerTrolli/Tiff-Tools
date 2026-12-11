"""German strings for main_window.py, inspector.py, widgets.py and __main__.py.

Keys are the English source strings exactly as passed to tr(). Undo-step names passed to
MainWindow.edit()/push_done() are translated there, so they are listed here too.
"""
from __future__ import annotations

DE = {
    # --- steps / navigation
    "Import": "Laden",
    "Align": "Ausrichten",
    "Crop": "Zuschneiden",
    "Finish": "Fertigstellen",
    "Export": "Speichern",
    "Next: Align": "Weiter: Ausrichten",
    "Next: Crop": "Weiter: Zuschneiden",
    "Next: Finish": "Weiter: Fertigstellen",
    "Next: Export": "Weiter: Speichern",
    "Starting…": "Wird gestartet…",
    # --- header / settings
    "Undo (Ctrl+Z)": "Rückgängig (Strg+Z)",
    "Redo (Ctrl+Y)": "Wiederholen (Strg+Y)",
    "Undo {step} (Ctrl+Z)": "Rückgängig: {step} (Strg+Z)",
    "Redo {step} (Ctrl+Y)": "Wiederholen: {step} (Strg+Y)",
    "Keyboard shortcuts (F1)": "Tastenkürzel (F1)",
    "Keyboard shortcuts": "Tastenkürzel",
    "Settings": "Einstellungen",
    "Appearance": "Darstellung",
    "Light": "Hell",
    "Dark": "Dunkel",
    "Restart TIFF Tools?": "TIFF Tools neu starten?",
    "The change takes effect after a restart. Your current work is kept.\n\nRestart now?":
        "Die Änderung wird nach einem Neustart wirksam. Ihre Arbeit bleibt erhalten.\n\nJetzt neu starten?",
    "Couldn't restart: {e}": "Neustart nicht möglich: {e}",
    # --- dialogs
    "Correct film distortion?": "Filmverzug korrigieren?",
    "The two sections are slightly distorted relative to each other, so some lines won't meet exactly at the seam.\n\nCorrect the distortion now?":
        "Die beiden Teile sind leicht gegeneinander verzogen, sodass einige Linien an der Naht nicht genau "
        "aufeinandertreffen.\n\nVerzerrung jetzt korrigieren?",
    "Replace the automatic correction?": "Automatische Korrektur ersetzen?",
    "This sheet has an automatic distortion correction based on thousands of matched details. Applying these points replaces it with a fit to just these pairs.":
        "Dieser Scan wurde automatisch entzerrt, auf Grundlage tausender übereinstimmender Details. "
        "Wenn Sie diese Punkte übernehmen, wird die Korrektur durch eine Anpassung an nur diese Punktpaare ersetzt.",
    "Start next drawing": "Nächste Zeichnung beginnen",
    "Discard the current drawing? It hasn't been exported since your last change.":
        "Aktuelle Zeichnung verwerfen? Sie wurde seit Ihrer letzten Änderung nicht gespeichert.",
    "Restore previous session?": "Letzte Sitzung wiederherstellen?",
    "You were working on a drawing last time:": "Sie haben zuletzt an dieser Zeichnung gearbeitet:",
    "Restore it?": "Möchten Sie sie wiederherstellen?",
    "Restore": "Wiederherstellen",
    "Start fresh": "Neu beginnen",
    "Quit TIFF Tools?": "TIFF Tools beenden?",
    "The merged drawing hasn't been exported since your last change.\n\nYour work is saved automatically and can be restored next time.":
        "Die zusammengesetzte Zeichnung wurde seit Ihrer letzten Änderung nicht gespeichert.\n\n"
        "Ihre Arbeit wird automatisch gesichert und kann beim nächsten Start wiederhergestellt werden.",
    "Something went wrong:\n\n{value}\n\nYour work is autosaved. Details were written to:\n{log}":
        "Es ist ein Fehler aufgetreten:\n\n{value}\n\nIhre Arbeit wurde automatisch gesichert. "
        "Einzelheiten stehen in:\n{log}",
    "TIFF scans": "TIFF-Scans",
    "Images": "Bilder",
    "All files": "Alle Dateien",
    "PDF documents": "PDF-Dokumente",
    "Add sheets": "Scans hinzufügen",
    "Save merged drawing": "Zusammengesetzte Zeichnung speichern",
    # --- undo-step names (edit() labels)
    "Show sheet": "Scan einblenden",
    "Hide sheet": "Scan ausblenden",
    "Make base sheet": "Basis-Scan festlegen",
    "Reorder sheets": "Scans umsortieren",
    "Rotate sheet 90°": "Scan um 90° drehen",
    "Invert sheet": "Scan invertieren",
    "Crop sheet": "Scan zuschneiden",
    "Auto-trim border": "Rand automatisch entfernen",
    "Reset crop": "Zuschnitt zurücksetzen",
    "Nudge sheet": "Scan verschieben",
    "Rotate sheet": "Scan drehen",
    "Move sheet": "Scan verschieben",
    "Scale sheet": "Scan skalieren",
    "Automatic alignment": "Automatische Ausrichtung",
    "Correct distortion": "Verzerrung korrigieren",
    "Match points": "Passpunkte setzen",
    "Rotate drawing": "Zeichnung drehen",
    "Crop drawing": "Zeichnung zuschneiden",
    "Fit crop to sheets": "Zuschnitt an Scans anpassen",
    "Trim to content": "Auf Inhalt",
    "Trim drawing to content": "Zeichnung auf Inhalt zuschneiden",
    "Change overlap mode": "Überlappung ändern",
    "Change color mode": "Farbmodus ändern",
    "Change threshold": "Schwellwert ändern",
    "Change resolution": "Auflösung ändern",
    "Add {n} sheet": "{n} Scan hinzufügen",
    "Add {n} sheets": "{n} Scans hinzufügen",
    "Remove {name}": "{name} entfernen",
    "Action failed ({label}): {e}": "Aktion fehlgeschlagen ({label}): {e}",
    # --- canvas hints (status strip)
    "<b>Click</b> a sheet to select it · <b>Wheel</b> zoom · <b>Drag</b> to pan":
        "<b>Klicken</b> wählt einen Scan aus · <b>Mausrad</b> zoomt · <b>Ziehen</b> verschiebt die Ansicht",
    "<b>Drag</b> the frame edges to crop the highlighted sheet · <b>Click</b> another sheet to crop it":
        "Rahmenkanten <b>ziehen</b>, um den markierten Scan zuzuschneiden · "
        "anderen Scan <b>anklicken</b>, um ihn zuzuschneiden",
    "This is exactly what will be exported · <b>Wheel</b> zoom · <b>Drag</b> to pan":
        "So wird die Datei gespeichert · <b>Mausrad</b> zoomt · <b>Ziehen</b> verschiebt die Ansicht",
    "Pan": "Ansicht verschieben",
    "<b>Drag</b> to move the red sheet · <b>Arrows</b> nudge 1 px (Shift 10) · <b>[ ]</b> rotate {d}° · <b>Alt+click</b> sets the pivot":
        "<b>Ziehen</b> verschiebt den roten Scan · <b>Pfeiltasten</b> verschieben um 1 px (Umschalt: 10) · "
        "<b>[ ]</b> dreht um {d}° · <b>Alt+Klick</b> setzt den Drehpunkt",
    "<b>Drag</b> around the pivot to rotate (Shift = fine) · <b>Alt+click</b> moves the pivot":
        "Um den Drehpunkt <b>ziehen</b>, um zu drehen (Umschalt = fein) · <b>Alt+Klick</b> verschiebt den Drehpunkt",
    "<b>Click</b> to place the rotation pivot – ideally on a detail in the overlap":
        "<b>Klicken</b>, um den Drehpunkt zu setzen – am besten auf ein Detail im Überlappungsbereich",
    "<b>Drag</b> to pan · <b>Wheel</b> zoom": "<b>Ziehen</b> verschiebt die Ansicht · <b>Mausrad</b> zoomt",
    "<b>Drag</b> the frame edges to crop · the image shows exactly what will be exported":
        "Rahmenkanten <b>ziehen</b>, um zuzuschneiden · das Bild zeigt genau, was gespeichert wird",
    "<b>Draw a line</b> along an edge that should be horizontal or vertical":
        "<b>Linie ziehen</b> entlang einer Kante, die waagerecht oder senkrecht sein soll",
    # --- loading
    "Loading {n} file…": "{n} Datei wird geladen…",
    "Loading {n} files…": "{n} Dateien werden geladen…",
    "Couldn't open: ": "Öffnen nicht möglich: ",
    "Black film borders were trimmed on {n} sheet. After aligning, check the frames in <b>Crop</b> and pull them tighter if black border remains.":
        "Bei {n} Scan wurde der schwarze Filmrand entfernt. Prüfen Sie nach dem Ausrichten die Rahmen unter "
        "<b>Zuschneiden</b> und ziehen Sie sie enger, falls noch ein schwarzer Rand sichtbar ist.",
    "Black film borders were trimmed on {n} sheets. After aligning, check the frames in <b>Crop</b> and pull them tighter if black border remains.":
        "Bei {n} Scans wurde der schwarze Filmrand entfernt. Prüfen Sie nach dem Ausrichten die Rahmen unter "
        "<b>Zuschneiden</b> und ziehen Sie sie enger, falls noch ein schwarzer Rand sichtbar ist.",
    "Inverted (looked like negative film): ": "Invertiert (sah nach Negativfilm aus): ",
    "Different resolution than the base sheet ({dpi} dpi): {names} – scaled to match.":
        "Andere Auflösung als der Basis-Scan ({dpi} dpi): {names} – wurde angepasst.",
    "Added {n} sheet.": "{n} Scan hinzugefügt.",
    "Added {n} sheets.": "{n} Scans hinzugefügt.",
    "No dark film border found.": "Kein dunkler Filmrand gefunden.",
    "Trimmed {n} sheet.": "Rand bei {n} Scan entfernt.",
    "Trimmed {n} sheets.": "Rand bei {n} Scans entfernt.",
    # --- align
    "The base sheet stays in place – select another sheet to move it.":
        "Der Basis-Scan bleibt an seinem Platz – wählen Sie einen anderen Scan zum Verschieben.",
    "Looking for matching details…": "Passende Details werden gesucht…",
    "<b>Aligned automatically</b> – {n} matching details. Check the overlay: aligned lines turn dark.":
        "<b>Automatisch ausgerichtet</b> – {n} übereinstimmende Details. Prüfen Sie die Überlagerung: "
        "Deckungsgleiche Linien erscheinen dunkel.",
    "Checking the film for distortion…": "Film wird auf Verzug geprüft…",
    "Check at 100 %": "Bei 100 % prüfen",
    "<b>Aligned.</b> The film stretched slightly between the two shots – lines are off by about {before} px. Correcting it brings that to about {after} px.":
        "<b>Ausgerichtet.</b> Der Film hat sich zwischen den beiden Aufnahmen leicht verzogen – Linien weichen "
        "um etwa {before} px ab. Mit der Korrektur sind es nur noch etwa {after} px.",
    "<b>Distortion corrected</b> – {before} px → {after} px remaining.":
        "<b>Verzerrung korrigiert</b> – Abweichung jetzt {after} px (vorher {before} px).",
    "Load at least two sheets to match points.": "Laden Sie mindestens zwei Scans, um Passpunkte zu setzen.",
    "Couldn't fit: {e}": "Anpassung nicht möglich: {e}",
    "<b>Aligned with {n} point pairs</b> – {msg}": "<b>Mit {n} Punktpaaren ausgerichtet</b> – {msg}",
    "Straightened by {d}°": "Um {d}° gerade ausgerichtet",
    "The drawing looks empty.": "Die Zeichnung scheint leer zu sein.",
    "Bending the sheet into place…": "Scan wird angepasst…",
    # --- export / jobs
    "Preview of the exported file": "Vorschau der gespeicherten Datei",
    "Saving {name}…": "{name} wird gespeichert…",
    "<b>Saved</b> {name} ({size})": "<b>Gespeichert:</b> {name} ({size})",
    "Open folder": "Ordner öffnen",
    "Please wait for the current task to finish.": "Bitte warten Sie, bis die aktuelle Aufgabe beendet ist.",
    "Something went wrong: {e}": "Es ist ein Fehler aufgetreten: {e}",
    "Failed: {msg}": "Fehlgeschlagen: {msg}",
    "Cancelled.": "Abgebrochen.",
    "Cancelling…": "Wird abgebrochen…",
    "Restoring your previous session…": "Letzte Sitzung wird wiederhergestellt…",
    "Cancel": "Abbrechen",
    # --- shortcuts dialog (keys and descriptions)
    "Ctrl+O": "Strg+O", "Ctrl+Z / Ctrl+Y": "Strg+Z / Strg+Y", "Wheel": "Mausrad",
    "Middle-drag / Space+drag": "Mittlere Maustaste ziehen / Leertaste+Ziehen",
    "F or Ctrl+0": "F oder Strg+0", "Ctrl+1": "Strg+1", "Ctrl+E": "Strg+E",
    "Arrows (Shift)": "Pfeiltasten (Umschalt)", "[ ] (Shift)": "[ ] (Umschalt)",
    "Alt+click": "Alt+Klick", "Click": "Klick", "Right-click marker": "Rechtsklick auf Markierung",
    "Esc": "Esc",
    "Zoom at the cursor": "Zoom an der Mauszeigerposition", "Pan": "Ansicht verschieben",
    "Undo / redo": "Rückgängig / Wiederholen",
    "Fit to window": "An Fenster anpassen", "100 % zoom": "100 % Zoom",
    "Move / rotate / pan tool": "Verschieben / Drehen / Ansicht verschieben",
    "Nudge sheet 1 px (10 px)": "Scan um 1 px verschieben (10 px)",
    "Rotate 0.01° (0.1°)": "Um 0,01° drehen (0,1°)",
    "Set rotation pivot": "Drehpunkt setzen",
    "Toggle color overlay": "Farbüberlagerung ein/aus",
    "Place point (left = target, right = moving)": "Punkt setzen (links = Ziel, rechts = Zu verschieben)",
    "Place without snapping": "Ohne Einrasten setzen",
    "Delete pair": "Punktpaar löschen",
    "Cancel pending point / leave": "Offenen Punkt verwerfen / Ansicht verlassen",
    # --- inspector: import
    "Add every section of one drawing.": "Fügen Sie alle Teile einer Zeichnung hinzu.",
    "Drag the TIFF or PDF files anywhere onto this window, or browse for them. The order doesn't matter – you'll match them up in Align.":
        "Ziehen Sie die TIFF- oder PDF-Dateien einfach in dieses Fenster oder suchen Sie sie über „Durchsuchen“. "
        "Die Reihenfolge spielt keine Rolle – die Teile passen Sie später unter „Ausrichten“ zusammen.",
    "{n} sheet": "{n} Scan",
    "{n} sheets": "{n} Scans",
    "black & white": "Schwarzweiß",
    "grayscale": "Graustufen",
    # --- inspector: crop
    "Previous sheet": "Vorheriger Scan",
    "Next sheet": "Nächster Scan",
    "The sheets are shown aligned, the others faintly behind. Pull the frame in until no black film border reaches into the neighbouring sheet.":
        "Die Scans werden ausgerichtet gezeigt, die übrigen blass dahinter. Ziehen Sie den Rahmen so weit "
        "nach innen, dass kein schwarzer Filmrand in den Nachbar-Scan hineinragt.",
    "Auto-trim film border": "Filmrand automatisch entfernen",
    "Trim all sheets": "Alle zuschneiden",
    "Auto-trim the film border on every sheet": "Filmrand bei jedem Scan automatisch entfernen",
    "Reset": "Zurücksetzen",
    "Use the whole image": "Ganzes Bild verwenden",
    "Orientation": "Ausrichtung",
    "90° left": "90° links",
    "90° right": "90° rechts",
    "Negative film (invert)": "Negativfilm (invertieren)",
    "Use these if a section was scanned sideways or as a negative (white lines on black).":
        "Nutzen Sie dies, wenn ein Teil quer oder als Negativ gescannt wurde (weiße Linien auf Schwarz).",
    "Scan": "Scan",
    # --- inspector: align
    "Sheet to move": "Zu verschieben",
    "Align to": "Ausrichten an",
    "Click the same detail in both sheets – they align themselves (P)":
        "Klicken Sie dasselbe Detail in beiden Scans an – die Ausrichtung geschieht von selbst (P)",
    "Align automatically": "Automatisch ausrichten",
    "Find matching details automatically": "Passende Details automatisch finden",
    "View": "Ansicht",
    "Color overlay": "Farbüberlagerung",
    "Normal": "Normal",
    "Aligned lines turn dark. Red or cyan fringes show where the sheets still differ.":
        "Deckungsgleiche Linien werden dunkel. Rote oder blaue Säume zeigen, wo die Scans noch abweichen.",
    "Fine-tune": "Feinjustierung",
    "Rotation": "Drehung",
    "Rotate {t}° around the pivot": "Um {t}° um den Drehpunkt drehen",
    "Reset rotation to 0°": "Drehung auf 0° zurücksetzen",
    "Scale": "Maßstab",
    "Base sheet can't be moved": "Basis-Scan nicht verschiebbar",
    "Advanced": "Erweitert",
    "  (base)": "  (Basis)",
    # --- inspector: match points
    "Rotate + move": "Drehen + Verschieben",
    "Rotate + move + resize": "Drehen + Verschieben + Skalieren",
    "Perspective (tilted shot) · 4+ pairs": "Perspektive (schräge Aufnahme) · ab 4 Paaren",
    "Fix warping (bend to fit) · 5+ pairs": "Verzug ausgleichen (anpassen) · ab 5 Paaren",
    "Click a detail on the <b>left</b>, then the same detail on the <b>right</b>. 2 pairs align the sheets; add 5 or more to also correct warping. Spread them out. Drag a marker to adjust, right-click to delete.":
        "Klicken Sie ein Detail <b>links</b> an, dann dasselbe Detail <b>rechts</b>. Mit 2 Punktpaaren werden die "
        "Scans ausgerichtet; ab 5 Paaren wird auch Verzug ausgeglichen. Verteilen Sie die Punkte über die ganze "
        "Fläche. Markierung ziehen zum Korrigieren, Rechtsklick zum Löschen.",
    "Correction": "Korrektur",
    "Snap to matching detail": "Am passenden Detail einrasten",
    "Hold Alt while clicking to place a point exactly where you click.":
        "Halten Sie Alt beim Klicken gedrückt, um den Punkt genau dort zu setzen, wo Sie klicken.",
    "Pair": "Paar",
    "Error": "Abweichung",
    "Details": "Details",
    "Clear": "Leeren",
    "Back to the overview without applying (Esc)": "Zurück zur Übersicht ohne Übernahme (Esc)",
    "Apply alignment": "Ausrichtung übernehmen",
    "1 pair placed – this correction needs {need}.": "1 Punktpaar gesetzt – diese Korrektur braucht {need}.",
    "{n} pairs placed – this correction needs {need}.": "{n} Punktpaare gesetzt – diese Korrektur braucht {need}.",
    "No pairs yet – start by clicking a sharp detail (a corner, a crossing, a circle centre) in the left sheet.":
        "Noch keine Punktpaare – klicken Sie zuerst ein scharfes Detail (Ecke, Kreuzung, Kreismittelpunkt) "
        "im linken Scan an.",
    "Use: Rotate + move + resize": "Wählen: Drehen + Verschieben + Skalieren",
    "Use: Perspective": "Wählen: Perspektive",
    "Use: Fix warping": "Wählen: Verzug ausgleichen",
    "{n} pairs": "{n} Punktpaare",
    "{n} pairs · largest error {e} px": "{n} Punktpaare · größte Abweichung {e} px",
    "RMS {rms} px · rotation {rot}° · scale {sc} %": "RMS {rms} px · Drehung {rot}° · Maßstab {sc} %",
    # --- inspector: finish
    "Rotate drawing": "Zeichnung drehen",
    "Angle": "Winkel",
    "Straighten by drawing a line": "Gerade ausrichten (Linie ziehen)",
    "Fit to sheets": "An Scans",
    "Fit the crop frame to all sheets": "Rahmen an alle Scans anpassen",
    "Crop to the drawn content": "Auf den gezeichneten Inhalt zuschneiden",
    "Drag the frame edges on the canvas to crop the merged drawing – pull them inside any black film border that is left at the outside.":
        "Ziehen Sie die Rahmenkanten im Bild, um die zusammengesetzte Zeichnung zuzuschneiden – "
        "am äußeren Rand verbliebene schwarze Filmränder lassen sich so abschneiden.",
    "Overlap": "Überlappung",
    "Seam": "Naht",
    "Darken": "Abdunkeln",
    "Top sheet covers (uses the list order)": "Oberer Scan deckt ab (nach Listenreihenfolge)",
    "Each spot comes from one sheet; the cut runs down the middle of the overlap. Cleanest result – no doubled lines.":
        "Jede Stelle stammt aus einem Scan; die Trennlinie verläuft mitten durch den Überlappungsbereich. "
        "Sauberstes Ergebnis – keine doppelten Linien.",
    "Keeps every line from all sheets. Lines double up wherever the sheets don't match perfectly.":
        "Behält alle Linien aus allen Scans. Wo die Scans nicht genau passen, erscheinen Linien doppelt.",
    "Sheets higher in the list cover the ones below.": "Scans weiter oben in der Liste überdecken die darunter.",
    # --- inspector: export
    "The canvas shows exactly what will be saved.": "Das Bild zeigt genau, was gespeichert wird.",
    "Format": "Format",
    "Color": "Farbe",
    "Black && white": "Schwarzweiß",
    "Grayscale": "Graustufen",
    "Resolution": "Auflösung",
    "Output": "Ergebnis",
    "Export…": "Speichern unter…",
    "Save the merged drawing (Ctrl+E)": "Zusammengesetzte Zeichnung speichern (Strg+E)",
    "Threshold {v}": "Schwellwert {v}",
    "1-bit": "1 Bit",
    "8-bit gray": "8 Bit Grau",
    "larger than A0": "größer als A0",
    # --- added: speck cleaning / combine / review fixes
    "Combine": "Kombinieren",
    "Clean up": "Bereinigen",
    "Remove specks only one scan has": "Punkte entfernen, die nur ein Scan hat",
    "Where the scans overlap, real lines appear in both. Small dots that only one scan shows (dust, scanner noise) are removed – but only where both scans clearly agree on the surrounding lines.":
        "Im Überlappungsbereich sind echte Linien in beiden Scans zu sehen. Kleine Punkte, die nur "
        "ein Scan zeigt (Staub, Scannerrauschen), werden entfernt – aber nur dort, wo beide Scans "
        "bei den umliegenden Linien eindeutig übereinstimmen.",
    "Also remove tiny dots everywhere": "Winzige Punkte überall entfernen",
    "Removes isolated dots of a few pixels anywhere in the drawing. Larger dots (e.g. in dash-dot lines) are kept.":
        "Entfernt einzelne Punkte von wenigen Pixeln in der ganzen Zeichnung. Größere Punkte "
        "(z. B. in Strichpunktlinien) bleiben erhalten.",
    "Combines the lines of all scans – fills gaps where one scan lost part of a line. Best after the distortion is corrected; otherwise lines can look doubled.":
        "Vereint die Linien aller Scans – füllt Lücken, wo einem Scan ein Stück Linie fehlt. Am "
        "besten nach der Verzerrungskorrektur; sonst können Linien doppelt wirken.",
    "Remove specks": "Punkte entfernen",
    "Remove tiny dots": "Winzige Punkte entfernen",
    "Remove {n} sheets": "{n} Scans entfernen",
    "Straighten with 2 points": "Gerade ausrichten (2 Punkte)",
    "Apply": "Anwenden",
    "Click a point on a long straight line (zoom in for precision).":
        "Klicken Sie auf einen Punkt einer langen geraden Linie (zum genauen Setzen hineinzoomen).",
    "Now zoom out, move to the other end of the same line, zoom in and click the second point.":
        "Jetzt herauszoomen, zum anderen Ende derselben Linie gehen, hineinzoomen und den zweiten Punkt setzen.",
    "The line is off by {d}°. Drag a point to fine-tune, then Apply.":
        "Die Linie weicht um {d}° ab. Punkte bei Bedarf verschieben, dann „Anwenden“.",
    "<b>Click</b> two points on a long straight line · <b>Drag</b> pans · <b>Wheel</b> zooms · drag a point to adjust":
        "<b>Klicken</b>: zwei Punkte auf einer langen Linie setzen · <b>Ziehen</b>: Ansicht verschieben · <b>Mausrad</b>: Zoom · Punkte lassen sich verschieben",
    "Wrong file? Click it in the list (Ctrl+click for several) and press Del.":
        "Falsche Datei? In der Liste anklicken (Strg+Klick für mehrere) und Entf drücken.",
    "Del": "Entf",
    "Remove selected scans (step 1)": "Markierte Scans entfernen (Schritt 1)",
    "Removed {n} scan(s).": "{n} Scan(s) entfernt.",
    "Undo": "Rückgängig",
    "The sheet changed meanwhile – please align again.":
        "Der Scan wurde inzwischen geändert – bitte erneut ausrichten.",
    # --- batch mode
    "Previous drawing": "Vorherige Zeichnung",
    "Next drawing": "Nächste Zeichnung",
    "End batch": "Stapel beenden",
    "Drawing {i} of {n}": "Zeichnung {i} von {n}",
    "({n} scans)": "({n} Scans)",
    "(1 scan)": "(1 Scan)",
    "{k} of {n} saved": "{k} von {n} gespeichert",
    "Sorting the scans into drawings…": "Scans werden den Zeichnungen zugeordnet…",
    "matched by content": "am Bildinhalt erkannt",
    "Not assigned (opened on their own at the end): ": "Nicht zugeordnet (werden am Ende einzeln geöffnet): ",
    "Several drawings recognised": "Mehrere Zeichnungen erkannt",
    "<b>{n} drawings recognised.</b> Process them one after the other?":
        "<b>{n} Zeichnungen erkannt.</b> Nacheinander bearbeiten?",
    "One after the other": "Nacheinander bearbeiten",
    "Load all together": "Alle zusammen laden",
    "<b>Already saved</b> as {name}": "<b>Bereits gespeichert</b> als {name}",
    "Batch finished": "Stapel fertig",
    "All {n} drawings are saved.": "Alle {n} Zeichnungen sind gespeichert.",
    "These drawings have not been saved yet:": "Diese Zeichnungen sind noch nicht gespeichert:",
    "End the batch anyway?": "Stapel trotzdem beenden?",
    "Replace file?": "Datei ersetzen?",
    "{name} already exists. Replace it?": "{name} gibt es schon. Ersetzen?",
    "Save as…": "Speichern unter…",
    "Save as {name}": "Speichern als {name}",
    "Saves next to the scans (Ctrl+E)": "Speichert neben den Scans (Strg+E)",
    "Continue with next drawing →": "Weiter mit nächster Zeichnung →",
    "Step 2 of 2: checking the film for distortion…": "Schritt 2 von 2: Film wird auf Verzerrung geprüft…",
    "Step 1 of 2: looking for matching details…": "Schritt 1 von 2: Passende Details werden gesucht…",
    "Film distortion found: about {before} px.": "Film-Verzerrung gefunden: etwa {before} px.",
    # --- start screen / tools
    "What would you like to do?": "Was möchten Sie tun?",
    "Merge drawings": "Zeichnungen zusammenfügen",
    "Batch conversion": "Stapel-Umwandlung",
    "Align the overlapping microfilm sections of an oversize drawing and merge them into one image.":
        "Die überlappenden Mikrofilm-Abschnitte einer übergroßen Zeichnung ausrichten und zu einem Bild zusammenfügen.",
    "Convert many TIF files at once to PDF or another format – each on its own or combined into one PDF.":
        "Viele TIF-Dateien auf einmal in PDF oder ein anderes Format umwandeln – einzeln oder zu einer PDF zusammengefügt.",
    "Tip: you can also drop files straight onto a tile.": "Tipp: Dateien können Sie auch direkt auf eine Kachel ziehen.",
    "The change takes effect after a restart.\n\nRestart now?": "Die Änderung wird nach einem Neustart wirksam.\n\nJetzt neu starten?",
    "Back to tool selection": "Zur Werkzeugauswahl",
    "Back to tool selection?": "Zur Werkzeugauswahl wechseln?",
    "This tool is not available yet.": "Dieses Werkzeug ist noch nicht fertig.",
    # --- automatic alignment of all sheets
    "Align all sheets automatically": "Alle Scans automatisch ausrichten",
    "Aligns every sheet onto its neighbour, one after the other": "Vergleicht alle Scans miteinander und richtet jeden an seinem Nachbarn aus",
    "Aligning {n} sheet automatically…": "{n} Scan wird automatisch ausgerichtet…",
    "Aligning {n} sheets automatically…": "{n} Scans werden automatisch ausgerichtet…",
    "Comparing every part with every other part and correcting film distortion.":
        "Jeder Teil wird mit jedem anderen verglichen, Film-Verzerrungen werden korrigiert.",
    "The sheets changed meanwhile – please align again.": "Die Scans wurden inzwischen geändert – bitte erneut ausrichten.",
    "<b>Aligned automatically</b> – {n} joint found.": "<b>Automatisch ausgerichtet</b> – {n} Übergang gefunden.",
    "<b>Aligned automatically</b> – {n} joints found.": "<b>Automatisch ausgerichtet</b> – {n} Übergänge gefunden.",
    "Film distortion corrected at {n} joint.": "Film-Verzerrung an {n} Übergang korrigiert.",
    "Film distortion corrected at {n} joints.": "Film-Verzerrung an {n} Übergängen korrigiert.",
    "<b>No overlap found for:</b> {names}. Place it with <b>Match points</b> or by dragging.":
        "<b>Keine Überlappung gefunden für:</b> {names}. Mit <b>Passpunkte setzen</b> oder durch Ziehen platzieren.",
    "Check the overlay: aligned lines turn dark.": "Prüfen Sie die Überlagerung: passende Linien werden dunkel.",
    "Save": "Speichern",
    "File: {name}": "Datei: {name}",
    "Folder: {folder}": "Ordner: {folder}",
    "Split drawings": "Zeichnungen trennen",
    "A scan contains several drawings? Cut each one out into its own file.":
        "Enthält ein Scan mehrere Zeichnungen? Jede einzeln ausschneiden und als eigene Datei speichern.",
    "Fill in": "Ergänzen",
    "Like Seam, plus details only the other scan has (faded spots, gaps in lines) are filled in – without doubling or thickening lines. Recommended.":
        "Wie Naht, zusätzlich werden Details ergänzt, die nur der andere Scan hat (blasse Stellen, Lücken in Linien) – ohne Linien zu verdoppeln oder zu verdicken. Empfohlen.",
    "Scans (TIFF, PDF)": "Scans (TIFF, PDF)",
    "Drop TIFF or PDF scans here": "TIFF- oder PDF-Scans hierher ziehen",
    "Version {v}": "Version {v}",
    "What's new (changelog)…": "Neuigkeiten (Änderungsprotokoll)…",
    "Close": "Schließen",
    "About TIFF Tools…": "Über TIFF Tools…",
    "About TIFF Tools": "Über TIFF Tools",
    "Developed by {company}": "Entwickelt von {company}",
}
