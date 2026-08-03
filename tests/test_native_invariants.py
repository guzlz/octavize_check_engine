# -*- coding: utf-8 -*-
"""v19.0.36.102.0 (2026-06-01) — Garde-fou statique : invariants natifs (Codex §B).

Échoue si un anti-pattern « contourne Odoo » réapparaît dans le code métier
(models/ + wizard/). Chaque anti-pattern porte une ALLOWLIST des fichiers où il
est ENCORE toléré aujourd'hui (= la liste de nettoyage Codex §11). Le test passe
tant que les occurrences restent dans l'allowlist ; il échoue si l'anti-pattern
apparaît AILLEURS (régression) — et chaque drop legacy doit RETIRER l'entrée
correspondante de l'allowlist (sinon l'invariant n'est pas verrouillé).

But : conduire chaque allowlist à l'ensemble vide. Un set non vide documente
précisément la dette restante, fichier par fichier.
"""
import os
import re

from odoo.tests.common import TransactionCase, tagged


# Chaque entrée : (clé lisible, regex compilée, allowlist de chemins relatifs
# tolérés aujourd'hui, raison + todo). Chemins en slashes POSIX.
_FORBIDDEN = [
    {
        "key": "chariot_location_write",
        "regex": re.compile(r"\b(chariot|pkg|package)\.write\(\s*\{\s*[\"']location_id[\"']"),
        "allow": set(),  # v19.0.37.14.0 — _engine_move_chariot DROPPÉ (chariot immobile P1).
        "why": "Déplacement de chariot par écriture directe location_id "
               "(band-aid _engine_move_chariot SUPPRIMÉ). Router via "
               "engine.stock.flow / stock.package._engine_transfer_to_location.",
    },
    {
        "key": "move_finished_state_write",
        "regex": re.compile(r"move_finished_ids\.write\("),
        "allow": set(),  # v19.0.37.16.0 — band-aid déjà droppé (v37.0.0) ; ne reste qu'un commentaire.
        "why": "Écriture directe de l'état des move_finished (state=done) au "
               "lieu de button_mark_done natif. SUPPRIMÉ : le natif "
               "button_mark_done stampe le lot VIN (validé headless dossier 254).",
    },
    {
        "key": "wo_mo_state_ready_write",
        "regex": re.compile(r"\.write\(\s*\{\s*[\"']state[\"']\s*:\s*[\"']ready[\"']"),
        "allow": set(),  # v19.0.37.19.0 — VIDÉ : tous les forçages d'état droppés.
        "why": "Déblocage d'un WO/MO par écriture directe state=ready/blocked "
               "(hors API native). SUPPRIMÉ : mrp.workorder.state est computed + "
               "readonly (depends qty_ready ← DAG blocked_by_workorder_ids), donc "
               "Odoo gère ready/blocked nativement ; le forçage custom se faisait "
               "écraser au recompute. NoGo/Go porté par le DAG natif + le gate "
               "requires_customer_approval (autorisation de START), pas par un "
               "forçage d'état.",
    },
    {
        "key": "operation_control_type_read",
        "regex": re.compile(r"operation_id\.engine_control_type_id"),
        "allow": set(),  # déjà propre — doit le rester.
        "why": "Le type de CQ vit sur le step de process, pas sur l'op routing "
               "(Codex §11).",
    },
]

# Répertoires de code métier vivant à scanner (pas migrations/ — historique figé,
# pas tests/ — contient les regex elles-mêmes).
_SCAN_DIRS = ("models", "wizard")


@tagged("post_install", "-at_install")
class TestNativeInvariants(TransactionCase):
    """Garde-fou anti-régression des invariants stock/MRP natifs (Codex)."""

    @classmethod
    def _module_root(cls):
        # .../octavize_check_engine/tests/<ce_fichier>  → remonte 2 niveaux.
        return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    @classmethod
    def _iter_py_lines(cls):
        """Itère (relpath_posix, lineno, code_line) sur le code métier, en
        ignorant les lignes de commentaire pur (band-aids = vrai code)."""
        root = cls._module_root()
        for sub in _SCAN_DIRS:
            base = os.path.join(root, sub)
            for dirpath, _dirs, files in os.walk(base):
                for fname in files:
                    if not fname.endswith(".py"):
                        continue
                    full = os.path.join(dirpath, fname)
                    rel = os.path.relpath(full, root).replace(os.sep, "/")
                    with open(full, encoding="utf-8") as fh:
                        for i, line in enumerate(fh, start=1):
                            if line.lstrip().startswith("#"):
                                continue
                            yield rel, i, line

    def test_no_native_bypass_regression(self):
        # Index unique des lignes scannées (un seul passage disque).
        scanned = list(self._iter_py_lines())
        self.assertTrue(scanned, "Aucun fichier scanné — chemin module cassé ?")

        for spec in _FORBIDDEN:
            regex, allow = spec["regex"], spec["allow"]
            offenders = sorted({
                "%s:%d" % (rel, ln)
                for rel, ln, line in scanned
                if regex.search(line) and rel not in allow
            })
            self.assertFalse(
                offenders,
                "Anti-pattern « %s » HORS allowlist (régression natif Odoo) :\n"
                "  %s\n%s\n"
                "→ Soit corriger (router via picking / API native), soit, si "
                "c'est un band-aid temporaire assumé, ajouter le fichier à "
                "l'allowlist de ce test AVEC un todo de retrait."
                % (spec["key"], "\n  ".join(offenders), spec["why"]),
            )

    def test_native_services_present(self):
        """Garde-fou positif : les briques natives cibles existent (sinon les
        drops legacy n'ont rien sur quoi s'appuyer).

        v19.0.38.159.0 (Inc 3a drop chariots) — les transferts de CHARIOT
        (transfer_chariot / transfer_dossier_chariot) et le résolveur
        engine.dossier._engine_get_chariot sont SUPPRIMÉS (isolation par owner) :
        on vérifie désormais leur ABSENCE + la présence du flux NoGo conservé."""
        self.assertIn(
            "engine.stock.flow", self.env,
            "Le service engine.stock.flow doit exister (transferts natifs).",
        )
        # v19.0.38.193.0 (Inc I — refonte zones) — la primitive chariot-colis
        # stock.package._engine_transfer_to_location est DROPPÉE (chariot = transport
        # physique identifié par la fiche OF, plus de colis logiciel ; cloisonnement
        # par ZONE de poste). L'assert qui EXIGEAIT sa présence est retiré.
        Dossier = self.env["engine.dossier"]
        self.assertFalse(
            hasattr(Dossier, "_engine_get_chariot"),
            "engine.dossier._engine_get_chariot doit avoir été SUPPRIMÉ "
            "(drop chariots, isolation par owner).",
        )
        Flow = self.env["engine.stock.flow"]
        for method in ("transfer_chariot", "transfer_dossier_chariot",
                       "receive_pending_magasin_returns"):
            self.assertFalse(
                hasattr(Flow, method),
                "engine.stock.flow.%s doit avoir été SUPPRIMÉ "
                "(drop chariots)." % method,
            )
        self.assertTrue(
            hasattr(Flow, "return_dossier_parts_to_customer"),
            "engine.stock.flow.return_dossier_parts_to_customer (NoGo) doit "
            "exister.",
        )
