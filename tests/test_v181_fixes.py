"""1.8.1 fixes: openFDA lost characters, AIFA rows identical without the street."""

import unittest

from airmed.collectors import it_aifa_manufacturing_sites as aifa
from airmed.util import fix_fda_text

LOST = "Â¿"


class TestFixFdaText(unittest.TestCase):
    def test_degree_restored(self):
        self.assertEqual(fix_fda_text(f"stability (25{LOST}C/60%RH)"), "stability (25°C/60%RH)")
        self.assertEqual(fix_fda_text(f"store at 77 {LOST}F."), "store at 77°F.")

    def test_other_lost_characters_marked_not_guessed(self):
        self.assertEqual(fix_fda_text(f"140{LOST}mol/l"), "140�mol/l")
        self.assertEqual(fix_fda_text(f"MediHoney{LOST} Gel"), "MediHoney� Gel")
        self.assertEqual(fix_fda_text(f"10{LOST}Capsules"), "10�Capsules")

    def test_clean_text_unchanged(self):
        for t in ("", "Plain text", "bioMérieux 2-8 °C"):
            self.assertEqual(fix_fda_text(t), t)
        self.assertEqual(fix_fda_text(None), "")


class TestAifaMerge(unittest.TestCase):
    def test_two_sites_in_one_town_become_one_row(self):
        raw = ("#FILE medicinali|officine_autorizzate_medicinali_30.06.2026.csv\n"
               "AZIENDA;INDIRIZZO;PROV\n"
               "ACS DOBFAR S.P.A.;VIA ROSSINI, 7/9/11 - TRIBIANO (MI);MI\n"
               "ACS DOBFAR S.P.A.;V.LE ADDETTA 2a/12-3/5 - TRIBIANO (MI);MI\n"
               "OTHER SPA;VIA ROMA 1 - FIRENZE (FI);FI\n"
               "#FILE gas medicinali|officine_autorizzate_gas_medicali_30.06.2026.csv\n"
               "AZIENDA;INDIRIZZO;PROV\nGAS SRL;VIA MILANO 3 - BERGAMO (BG);BG\n"
               "#FILE sostanze attive|OFFICINE_API_GIUGNO_2025.csv\n"
               "Denominazione;Indirizzo;Prov\nAPI SPA;VIA PO 9 - TORINO (TO);TO\n").encode("utf-8")
        rows = aifa.parse(raw, min_rows=False)
        dobfar = [r for r in rows if r["company"].startswith("ACS DOBFAR")]
        self.assertEqual(len(dobfar), 1)
        self.assertEqual(dobfar[0]["sites"], 2)
        self.assertEqual(dobfar[0]["town"], "TRIBIANO")
        self.assertTrue(all(r["sites"] == 1 for r in rows if r is not dobfar[0]))
        self.assertEqual(sum(r["sites"] for r in rows), 5)


if __name__ == "__main__":
    unittest.main()
