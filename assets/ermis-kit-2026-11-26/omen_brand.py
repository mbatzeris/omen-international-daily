# -*- coding: utf-8 -*-
"""
OMEN FINANCE · Brand kit για PDF (ReportLab).

ΚΑΝΟΝΑΣ: Ο ΕΡΜΗΣ ΔΕΝ σχεδιάζει ποτέ το logo ή την κεφαλίδα από την αρχή. Κάνει import αυτό το αρχείο
και καλεί logo(), header_first(), header_later(). Καμία αλλαγή σε γραμματοσειρά, μέγεθος, χρώμα ή απόσταση.

Χρήση:
    from omen_brand import register_fonts, logo, header_first, header_later, COLORS
    register_fonts("/path/to/fonts")
    def on_first(c, doc): header_first(c, "ΔΙΕΘΝΕΙΣ ΑΓΟΡΕΣ · ΗΜΕΡΗΣΙΑ ΕΝΗΜΕΡΩΣΗ", "Πέμπτη 26 Νοεμβρίου 2026",
                                       "ΣΥΝΕΔΡΙΑΣΗ ΤΕΤΑΡΤΗΣ 25/11 · ΗΠΑ ΚΑΙ ΕΥΡΩΠΗ", "ΣΥΝΤΑΞΗ 08:45 ΩΡΑ ΑΘΗΝΑΣ")
    def on_later(c, doc): header_later(c, "ΔΙΕΘΝΕΙΣ ΑΓΟΡΕΣ · ΗΜΕΡΗΣΙΑ · 26/11/2026")

Έλεγχος μετά την παραγωγή (pdffonts): πρέπει να υπάρχει γραμματοσειρά με όνομα που τελειώνει σε «-Medium» και
περιέχει «CormorantGaramond». Αν εμφανίζεται «CormorantGaramond-Light», το logo είναι λάθος.
"""
import os
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm

COLORS = {
    "NAVY": "#0C1A2E", "INK": "#1A2535", "MID": "#445066", "MUTED": "#6B7A8D", "LIGHT": "#9AA3B0",
    "GOLD": "#C9A84C", "GOLD_T": "#9C7A2B", "GOLD_L": "#E0C070", "RULE": "#DDD8CE", "TILE": "#F5F2EB",
    "PAPER": "#FBF9F4", "UP": "#2A7A50", "DOWN": "#B83030", "FLAT": "#A3ACB8",
}
C = {k: HexColor(v) for k, v in COLORS.items()}

W, H = A4
ML = MR = 18 * mm          # περιθώρια σελίδας

FONT_FILES = {                # όνομα στο ReportLab → αρχείο
    "Inter": "Inter-Regular.ttf", "Inter-Light": "Inter-Light.ttf", "Inter-Medium": "Inter-Medium.ttf",
    "Inter-SemiBold": "Inter-SemiBold.ttf", "Inter-Bold": "Inter-Bold.ttf",
    "Serif": "NotoSerif-400.ttf", "Serif-Medium": "NotoSerif-500.ttf", "Serif-SemiBold": "NotoSerif-600.ttf",
    "Cormorant": "CormorantGaramond-500.ttf",      # ΜΟΝΟ 500 (Medium). ΟΧΙ Light, ΟΧΙ 400.
}

def register_fonts(font_dir):
    for name, f in FONT_FILES.items():
        path = os.path.join(font_dir, f)
        if not os.path.exists(path):
            raise FileNotFoundError(f"Λείπει η γραμματοσειρά {f} — η έκδοση ΔΕΝ παράγεται με υποκατάστατο.")
        pdfmetrics.registerFont(TTFont(name, path))

def spaced(c, x, y, text, font, size, tracking, color, align="left"):
    """Κείμενο με αραίωση γραμμάτων. Τα κενά ανάμεσα στις λέξεις ΔΙΑΤΗΡΟΥΝΤΑΙ (σχεδιάζονται ως χαρακτήρες)."""
    widths = [pdfmetrics.stringWidth(ch, font, size) for ch in text]
    total = sum(widths) + tracking * (len(text) - 1)
    if align == "right": x -= total
    elif align == "center": x -= total / 2
    c.setFont(font, size); c.setFillColor(color)
    for ch, w in zip(text, widths):
        c.drawString(x, y, ch); x += w + tracking
    return total

def logo(c, x, y, scale=1.0, full=True):
    """Logo Omen Finance.
    full=True  (σελίδα 1): OMEN · χρυσή γραμμή 0,8pt στο πλάτος του OMEN · FINANCE κεντραρισμένο.
    full=False (εσωτερικές σελίδες): μόνο OMEN, scale 0.62. Χωρίς υπότιτλο, χωρίς άλλο κείμενο από κάτω."""
    w = spaced(c, x, y, "OMEN", "Cormorant", 21 * scale, 5.2 * scale, C["NAVY"])
    if full:
        c.setStrokeColor(C["GOLD"]); c.setLineWidth(0.8)
        c.line(x, y - 4.2 * scale, x + w, y - 4.2 * scale)
        spaced(c, x + w / 2, y - 12.2 * scale, "FINANCE", "Inter-Light", 6.4 * scale, 3.4 * scale, C["GOLD_T"], align="center")
    return w

def header_first(c, product, edition_date, left_line, right_line):
    """Κεφαλίδα σελίδας 1. product π.χ. «ΔΙΕΘΝΕΙΣ ΑΓΟΡΕΣ · ΗΜΕΡΗΣΙΑ ΕΝΗΜΕΡΩΣΗ» ή «ΠΡΩΙΝΗ ΕΝΗΜΕΡΩΣΗ · EURONEXT ATHENS»."""
    top = H - 15 * mm
    logo(c, ML, top - 14, 1.0, True)
    spaced(c, W - MR, top - 4, product, "Inter-Medium", 6.6, 1.6, C["GOLD_T"], "right")
    c.setFont("Serif", 12); c.setFillColor(C["INK"]); c.drawRightString(W - MR, top - 19, edition_date)
    c.setStrokeColor(C["NAVY"]); c.setLineWidth(1.1); c.line(ML, top - 33, W - MR, top - 33)
    spaced(c, ML, top - 42, left_line, "Inter", 6.3, 1.2, C["MUTED"])
    spaced(c, W - MR, top - 42, right_line, "Inter", 6.3, 1.2, C["MUTED"], "right")

def header_later(c, right_text):
    """Κεφαλίδα σελίδων 2+: μικρό logo (μόνο OMEN), δεξιά κείμενο σε ΓΚΡΙ (όχι χρυσό), λεπτή γραμμή."""
    top = H - 13 * mm
    logo(c, ML, top - 8, 0.62, False)
    spaced(c, W - MR, top - 7, right_text, "Inter", 6.3, 1.3, C["MUTED"], "right")
    c.setStrokeColor(C["RULE"]); c.setLineWidth(0.6); c.line(ML, top - 14, W - MR, top - 14)

def tile_bar_color(kind, change):
    """Χρώμα γραμμής πάνω από πλακίδιο.
    kind: 'price' (δείκτης, μετοχή, εμπόρευμα) ή 'level' (απόδοση, VIX, τζίρος, εύρος χωρίς κατεύθυνση).
    Επιστρέφει None όταν ΔΕΝ μπαίνει γραμμή."""
    if kind != "price" or change == 0:
        return None
    return C["UP"] if change > 0 else C["DOWN"]

if __name__ == "__main__":
    # Παράγει δείγμα κεφαλίδας για οπτικό έλεγχο: python3 omen_brand.py <fonts_dir> <out.pdf>
    import sys
    from reportlab.pdfgen import canvas
    register_fonts(sys.argv[1] if len(sys.argv) > 1 else "fonts")
    out = sys.argv[2] if len(sys.argv) > 2 else "omen_header_reference.pdf"
    c = canvas.Canvas(out, pagesize=A4)
    header_first(c, "ΔΙΕΘΝΕΙΣ ΑΓΟΡΕΣ · ΗΜΕΡΗΣΙΑ ΕΝΗΜΕΡΩΣΗ", "Πέμπτη 26 Νοεμβρίου 2026",
                 "ΣΥΝΕΔΡΙΑΣΗ ΤΕΤΑΡΤΗΣ 25/11 · ΗΠΑ ΚΑΙ ΕΥΡΩΠΗ", "ΣΥΝΤΑΞΗ 08:45 ΩΡΑ ΑΘΗΝΑΣ")
    c.showPage()
    header_later(c, "ΔΙΕΘΝΕΙΣ ΑΓΟΡΕΣ · ΗΜΕΡΗΣΙΑ · 26/11/2026")
    c.save()
