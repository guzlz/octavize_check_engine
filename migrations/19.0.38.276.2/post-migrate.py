"""v19.0.38.276.0 — Architecture BOM DÉFINITIVE (décision Augustin 2026-06-10).

Corrige le ré-étagement v38.274 qui avait fait du bloc/vilo de faux « sous-ensembles
à assembler » avec une BOM bâtarde (le bloc figurait dans sa PROPRE BOM = auto-
référence « deux produits dans un »).

Architecture cible (native, scalable, 1 BOM par moteur) :
  - Le BLOC et le VILO sont des PIÈCES du moteur (cores sériés), rectifiées EN PLACE
    (même n° de série). PAS des produits fabriqués.
  - La CULASSE reste un sous-ensemble ASSEMBLÉ (produit fini distinct de son core nu)
    → garde sa BOM (59/60), inchangée.
  - Les CHEMISES du bloc = pièce OPTIONNELLE, posée par le rectifieur via le wizard
    « pièces optionnelles » (engine_add_optional_parts : conso magasin + coût moteur,
    pas de refacturation). Elles vivent dans une BOM bloc RÉDUITE = chemises seules
    (sert UNIQUEMENT de catalogue au wizard ; le helper _engine_has_structural_lines
    la traite comme une BOM-guide → le bloc reste une PIÈCE au démontage, pas éclaté).

Effets data :
  1. BOM 52 (bloc) : retirer la ligne AUTO-RÉFÉRENCE (bloc core dans sa propre BOM).
     Ne garder QUE les chemises (optionnelles). Corriger product_tmpl_id (résidu Kit
     Bloc 229 → vrai tmpl du bloc core). Renommer le code (plus « ASM »).
  2. BOM 53 (vilo) : déjà vide. Corriger product_tmpl_id (230 → tmpl vilo core).
     Renommer. Le vilo = rectif pure, pas de pièce posée → BOM peut rester vide
     (le wizard n'y trouvera rien, ce qui est correct).

Le ré-étagement de la BOM moteur 61 (cores bloc/vilo en pièces, habillage remonté,
short-bloc sorti) a déjà été fait en 38.274 et reste valable — on n'y retouche pas.

Idempotent (rejouable).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

BOM_BLOC = 52
BOM_VILO = 53
CORE_BLOC = 1075       # product.product bloc core
CORE_VILO = 1076       # product.product vilo core


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Bom = env["engine.bom"]
    Line = env["engine.bom.line"]
    Product = env["product.product"]

    bloc = Bom.browse(BOM_BLOC).exists()
    vilo = Bom.browse(BOM_VILO).exists()

    # ------------------------------------------------------------------
    # 1. BOM BLOC (52) — retirer l'auto-référence, garder les chemises, tmpl propre.
    # ------------------------------------------------------------------
    if bloc:
        try:
            core = Product.browse(CORE_BLOC).exists()
            # retirer toute ligne pointant le core lui-même (auto-référence absurde).
            self_lines = bloc.bom_line_ids.filtered(
                lambda l: l.product_id.id == CORE_BLOC)
            if self_lines:
                self_lines.unlink()
                _logger.info("[38.276] BOM Bloc 52 : ligne auto-référence (bloc core) retirée.")
            # les chemises restantes doivent être OPTIONNELLES (pièces posées au besoin).
            for line in bloc.bom_line_ids:
                if not line.optional:
                    line.optional = True
            # product_tmpl_id cohérent avec le core (résidu « Kit Bloc » 229 → tmpl du core).
            if core and bloc.product_tmpl_id.id != core.product_tmpl_id.id:
                bloc.product_tmpl_id = core.product_tmpl_id.id
            # renommer : ce n'est plus un « assemblage », c'est la liste des pièces
            # posables sur le bloc (chemises).
            if bloc.code and "ASM" in (bloc.code or ""):
                bloc.code = bloc.code.replace("BLOC-ASM", "BLOC-PIECES")
            _logger.info(
                "[38.276] BOM Bloc 52 = chemises optionnelles seules (%s ligne(s)), "
                "tmpl=%s, code=%s.",
                len(bloc.bom_line_ids), bloc.product_tmpl_id.id, bloc.code)
        except Exception:  # noqa: BLE001
            _logger.exception("[38.276] nettoyage BOM Bloc 52 échoué.")

    # ------------------------------------------------------------------
    # 2. BOM VILO (53) — vide, tmpl propre, renommée.
    # ------------------------------------------------------------------
    if vilo:
        try:
            core = Product.browse(CORE_VILO).exists()
            # purge toute ligne résiduelle (le vilo = rectif pure, rien à poser).
            if vilo.bom_line_ids:
                vilo.bom_line_ids.unlink()
            if core and vilo.product_tmpl_id.id != core.product_tmpl_id.id:
                vilo.product_tmpl_id = core.product_tmpl_id.id
            if vilo.code and "ASM" in (vilo.code or ""):
                vilo.code = vilo.code.replace("VILEBREQUIN-ASM", "VILEBREQUIN-PIECES")
            _logger.info(
                "[38.276] BOM Vilo 53 vidée (rectif pure), tmpl=%s, code=%s.",
                vilo.product_tmpl_id.id, vilo.code)
        except Exception:  # noqa: BLE001
            _logger.exception("[38.276] nettoyage BOM Vilo 53 échoué.")

    # ------------------------------------------------------------------
    # 3. Filet : s'assurer qu'AUCUNE ligne de la BOM moteur 61 ne pointe encore les
    #    faux kits 954/955 (Kit Bloc / Kit Vilo) — le moteur consomme les CORES.
    # ------------------------------------------------------------------
    try:
        root = Bom.browse(61).exists()
        if root:
            bad = root.bom_line_ids.filtered(
                lambda l: l.product_id.id in (954, 955))
            if bad:
                bad.unlink()
                _logger.warning(
                    "[38.276] BOM moteur 61 : %s ligne(s) Kit Bloc/Vilo (954/955) "
                    "retirée(s) — le moteur consomme les cores 1075/1076.", len(bad))
    except Exception:  # noqa: BLE001
        _logger.exception("[38.276] filet BOM moteur 61 échoué.")
