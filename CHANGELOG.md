# Änderungsprotokoll – TIFF Tools

Versionsschema **MAJOR.MINOR.PATCH**:

- **Fehlerbehebung** → letzte Stelle steigt (1.0.0 → 1.0.1)
- **Neue Funktionen oder mittlere Änderungen** → mittlere Stelle steigt (1.0.1 → 1.1.0)
- **Mehrere größere Neuerungen oder Umbauten** → erste Stelle steigt (1.x → 2.0.0)

---

## Version 1.0.1 – 13.12.2026

### Fehlerbehebungen
- Die Meldung beim Anpassen eines Scans („Scan wird angepasst…“) erscheint jetzt auf Deutsch statt auf Englisch.
- Schlägt der Neustart nach einer Einstellungsänderung auf dem Startbildschirm fehl, erscheint jetzt eine Meldung, statt dass nichts passiert.
- Fehler beim Einrasten von Passpunkten und bei Darstellungsdetails werden jetzt in die Protokolldatei geschrieben, statt verschluckt zu werden.

### Intern
- Ausrichten und Stapelbetrieb des Zusammenfügen-Werkzeugs in eigene Dateien ausgelagert (main_window.py war über 1.900 Zeilen lang).
- Neue Tests für das Hauptfenster (Laden, Ausrichten, Speichern als TIFF/PDF, Stapelbetrieb, Wiederherstellen, Passpunkte) und eine Prüfung, dass jeder sichtbare Text eine deutsche Übersetzung hat.
- GitHub Actions: Tests laufen bei jedem Push unter Windows; die portable exe lässt sich bei Bedarf per „Build exe“ in GitHub bauen.

---

## Version 1.0.0 – 11.12.2026

Erste offizielle Version mit drei Werkzeugen auf dem Startbildschirm.

### Zeichnungen zusammenfügen
- Mikrofilm-Scans übergroßer Zeichnungen, die in 2–4 überlappenden Teilen gescannt wurden, zu einer Zeichnung zusammensetzen.
- Ablauf in fünf Schritten: Laden → Ausrichten → Zuschneiden → Fertigstellen → Speichern.
- Automatisches Ausrichten aller Teile anhand gemeinsamer Merkmale und gerader Linien; Passpunkte zum Nachhelfen von Hand.
- Erkennt und korrigiert Verzerrungen des Films an den Übergängen.
- Überlappung „Ergänzen“ (Standard): fehlende Details werden aus dem anderen Scan übernommen, ohne Linien und Text dicker zu machen.
- Stapelbetrieb: viele Scans auf einmal hineinziehen – die Teile jeder Zeichnung werden automatisch erkannt, nacheinander bearbeitet und als `<Name>_merged.tif` gespeichert.
- Schwarzen Filmrand automatisch entfernen; Speichern als TIFF (G4) oder PDF.

### Stapel-Umwandlung
- Beliebig viele Dateien hineinziehen und einzeln umwandeln (PDF, TIFF, PNG, JPEG) mit Präfix und Suffix im Dateinamen.
- Oder alle Dateien zu einer PDF zusammenfassen – Reihenfolge nach Name, Datum, Größe oder per Ziehen.

### Zeichnungen trennen
- Erkennt mehrere Zeichnungen auf einem Scan und speichert jede als eigene Datei.
- Erkennt auch Blätter, die durch Linien in Felder mit je einer Zeichnung aufgeteilt sind.
- Begradigt jede Zeichnung an ihrem Rahmen (schiefe oder gebogene Rahmenlinien durch den Film).

### Allgemein
- PDF-Dateien werden in allen Werkzeugen gelesen; eingescannte PDF-Seiten verlustfrei in Originalauflösung.
- Deutsche und englische Oberfläche, helles und dunkles Erscheinungsbild.
- Versionsnummer, dieses Änderungsprotokoll und „Über TIFF Tools“ (entwickelt von Troll-IT) im Einstellungsmenü.
