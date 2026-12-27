"""La relance anglaise ne publie jamais un annuaire incomplet (hors ligne)."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import collecte_clubs
from ttlogos import angleterre, catalogue
from ttlogos.reseau import Client


def club(identifiant):
    return {"state": "updated", "id": identifiant,
            "data": {"id": identifiant, "name": f"Club {identifiant}"}}


def page(items, suivante):
    return {"items": items, "next": suivante}


def reponse(statut, corps=None):
    retour = Mock(status_code=statut)
    if isinstance(corps, Exception):
        retour.json.side_effect = corps
    else:
        retour.json.return_value = corps
    return retour


def client_factice(*reponses):
    return SimpleNamespace(session=SimpleNamespace(get=Mock(side_effect=reponses)))


class TestRelanceAngleterre(unittest.TestCase):
    def test_flux_complet(self):
        client = client_factice(reponse(200, page([club(1)], "?afterId=1")),
                                 reponse(200, page([club(2)], "?afterId=2")),
                                 reponse(200, page([], "?afterId=2")))
        self.assertEqual([c.numero for c in angleterre.liste_des_clubs(client)], ["EN1", "EN2"])

    def test_premiere_page_indisponible(self):
        for statut in (404, 503):
            with self.subTest(statut=statut), self.assertRaises(angleterre.SourceEnMaintenance):
                angleterre.liste_des_clubs(client_factice(reponse(statut)))

    def test_pagination_interrompue(self):
        for erreur in (reponse(404), reponse(503), reponse(500),
                       reponse(200, ValueError("JSON tronqué")),
                       reponse(200, {"next": "?afterId=2"}),
                       reponse(200, {"items": [club(2)]}),
                       reponse(200, page([{}], "?afterId=2")),
                       reponse(200, page([club(2)], "?afterId=1")),
                       TimeoutError("délai dépassé")):
            with self.subTest(erreur=erreur), self.assertRaises(angleterre.CollecteIncomplete):
                angleterre.liste_des_clubs(client_factice(
                    reponse(200, page([club(1)], "?afterId=1")), erreur))

    def test_plafond_de_pages_non_atteint_integralement(self):
        with self.assertRaises(angleterre.CollecteIncomplete):
            angleterre.liste_des_clubs(client_factice(
                reponse(200, page([club(1)], "?afterId=1"))), pages_max=1)

    def test_statut_final_503_conserve(self):
        client = Client(lever_erreur_statut=False)
        adaptateur = client.session.get_adapter(angleterre.FLUX)
        self.assertFalse(adaptateur.max_retries.raise_on_status)
        self.assertIn(503, adaptateur.max_retries.status_forcelist)
        self.assertTrue(Client().session.get_adapter(angleterre.FLUX).max_retries.raise_on_status)

    def test_entree_cli_et_catalogue(self):
        """Exécute le même main() que GitHub Actions ; compare le fichier sur disque."""
        cas = [
            ("404", [reponse(404)], 0, "source_disponible=false\n", False),
            ("503", [reponse(503)], 0, "source_disponible=false\n", False),
            ("partiel", [reponse(200, page([club(1)], "?afterId=1")), reponse(404)], 1, "", False),
            ("vide", [reponse(200, page([], angleterre.FLUX))], 1, "", False),
            ("autre erreur", [reponse(500)], 1, "", False),
            ("complet", [reponse(200, page([club(1)], "?afterId=1")),
                         reponse(200, page([], "?afterId=1"))], 0, "source_disponible=true\n", True),
        ]
        enregistrer, charger = catalogue.enregistrer, catalogue.charger
        for nom, reponses, code, sortie, ecriture in cas:
            with self.subTest(nom=nom), tempfile.TemporaryDirectory() as dossier:
                chemin = Path(dossier) / "clubs.csv"
                output = Path(dossier) / "output.txt"
                output.touch()
                enregistrer([catalogue.Club(pays="FR", numero="FR1", nom="Ancien club")], chemin)
                avant = chemin.read_bytes()
                with patch.object(sys, "argv", ["collecte_clubs.py", "--source", "angleterre", "--dep", "tous"]), \
                     patch.dict(os.environ, {"GITHUB_OUTPUT": str(output)}), \
                     patch.object(collecte_clubs, "Client", return_value=client_factice(*reponses)), \
                     patch.object(catalogue, "charger", side_effect=lambda: charger(chemin)), \
                     patch.object(catalogue, "charger_corrections", return_value={}), \
                     patch.object(catalogue, "enregistrer", side_effect=lambda clubs: enregistrer(clubs, chemin)) as ecrire:
                    self.assertEqual(collecte_clubs.main(), code)
                    self.assertEqual(ecrire.called, ecriture)
                self.assertEqual(output.read_text(), sortie)
                if ecriture:
                    self.assertEqual({c.numero for c in charger(chemin)}, {"FR1", "EN1"})
                else:
                    self.assertEqual(chemin.read_bytes(), avant)


if __name__ == "__main__":
    unittest.main()
