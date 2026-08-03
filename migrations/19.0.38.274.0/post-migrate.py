"""v19.0.38.274.0 — Ré-étagement BOM moteur (décision Augustin 2026-06-10).

Le short-bloc (produit VENDABLE acheté tout monté) servait de NIVEAU phantom
fourre-tout dans la BOM moteur : Odoo le traversait, descendait dans Kit Bloc /
Kit Vilo (normaux+sériés porteurs d'un engine_rectif_mode) et créait un sous-OF
ASSEMBLANT pour chacun, avec des BOM sur-garnies (vilo + cales + spis + poulie… ;
bloc + carter + cloison…). Résultat faux : le bloc/vilo ressortaient « assemblés »
alors qu'en vrai le bloc n'a que ses chemises et le vilo est seul, tout le reste
étant monté AU MONTAGE moteur.

RÈGLE (patron tous moteurs) : un sous-ensemble est un NIVEAU de la BOM moteur SSI
il est matérialisé ENTIER pendant le recond. Sinon = produit autonome avec sa
propre BOM, HORS BOM moteur.

Cible M97.01 (3 sous-OF, 3 gestes) :
  - Culasse B1/B2 (386/387) : sous-OF assemble (produit distinct, nouveau lot) — INCHANGÉ.
  - Bloc (core 1075) : pièce directe du moteur. Sous-OF = rectif + POSE des 6 chemises
    sur le core (assemble_onto_core), le core garde son lot. BOM 52 re-pointée sur
    1075 = {bloc core (non-opt) + chemises (opt)}.
  - Vilo (core 1076) : pièce directe du moteur. Sous-OF = rectif PURE (n'assemble rien).
    BOM 53 re-pointée sur 1076 et VIDÉE (porteur de routing RECT seul ; BOM vide ⇒ le
    vilo core reste FEUILLE au démontage, cf _engine_explode_leaves qui n'explose que
    les sous-BOM AVEC lignes).

Le short-bloc (983) SORT de la BOM moteur 61 mais GARDE sa BOM 51 (passée
phantom→normal) : produit autonome acheté + unbuildé pour stock pièces.
Tout l'habillage (ex-short-bloc + ex-bloc + ex-vilo) REMONTE dans la BOM moteur 61
(monté au montage final).

Idempotent (rejouable) : chaque bloc skip si déjà fait + try/except + log (un
routing/BOM bancal ne bloque pas l'upgrade).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

# IDs M97.01 (staging flat_staging_v2 ; mêmes xmlid en prod via seed).
BOM_ROOT = 61          # BOM-M97.01-EVO2 (moteur 422)
BOM_BLOC = 52          # BOM-BLOC-ASM → re-pointée sur core 1075
BOM_VILO = 53          # BOM-VILEBREQUIN-ASM → re-pointée sur core 1076, vidée
BOM_SHORT = 51         # BOM-SHORT-BLOC → phantom→normal, hors moteur
CORE_BLOC = 1075       # product.product bloc core (tmpl 326, serial, mode=bloc)
CORE_VILO = 1076       # product.product vilo core (tmpl 327, serial, mode=vilebrequin)
KIT_BLOC = 954         # product.product Kit Bloc (tmpl 229) — sort de l'arbre recond
KIT_VILO = 955         # product.product Kit Vilo (tmpl 230) — sort de l'arbre recond
SHORT_BLOC_PROD = 983  # product.product Short bloc — sort de la BOM moteur
TMPL_KIT_BLOC = 229
TMPL_KIT_VILO = 230


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Bom = env["engine.bom"]
    Line = env["engine.bom.line"]

    root = Bom.browse(BOM_ROOT).exists()
    bloc = Bom.browse(BOM_BLOC).exists()
    vilo = Bom.browse(BOM_VILO).exists()
    short = Bom.browse(BOM_SHORT).exists()
    if not root:
        _logger.warning("[38.274] BOM moteur %s introuvable — skip ré-étagement.",
                        BOM_ROOT)
        return

    def root_has_product(pid):
        return bool(root.bom_line_ids.filtered(lambda l: l.product_id.id == pid))

    # 1. Kits Bloc/Vilo : retirer engine_rectif_mode (les CORES le portent ; les
    #    kits ne doivent plus jamais être sélectionnés comme cible de sous-OF).
    try:
        env["product.template"].browse(
            [TMPL_KIT_BLOC, TMPL_KIT_VILO]
        ).write({"engine_rectif_mode": False})
        _logger.info("[38.274] engine_rectif_mode retiré des tmpl Kit Bloc/Vilo.")
    except Exception:  # noqa: BLE001
        _logger.exception("[38.274] retrait mode kits échoué.")

    # 2. BOM BLOC (52) : déplacer l'HABILLAGE vers le moteur, re-pointer sur le core
    #    1075, garder {bloc core (non-opt) + chemises (opt)}.
    if bloc:
        try:
            for line in bloc.bom_line_ids:
                pid = line.product_id.id
                # GARDER sur le sous-OF bloc : le core (sa pièce de base) + tout
                # l'OPTIONNEL (= les chemises rapportées, posées à la rectif).
                if pid in (CORE_BLOC, KIT_BLOC) or line.optional:
                    continue
                # habillage NON-optionnel (carter, cloison, boîtier, crépine,
                # séparateurs, plaque eau) → remonte au moteur (monté au montage),
                # sinon supprime le doublon si déjà présent.
                if root_has_product(pid):
                    line.unlink()
                else:
                    line.bom_id = BOM_ROOT
                    line.operation_id = False
            # re-pointer la BOM sur le CORE (le sous-OF cible le core, pas le kit).
            if bloc.product_id.id != CORE_BLOC:
                bloc.product_id = CORE_BLOC
            # garantir que le core figure en ligne non-opt (auto-réf : le démontage
            # le voit comme feuille via le garde `visited`).
            if not bloc.bom_line_ids.filtered(
                    lambda l: l.product_id.id == CORE_BLOC and not l.optional):
                Line.create({
                    "bom_id": BOM_BLOC, "product_id": CORE_BLOC,
                    "product_qty": 1.0, "optional": False,
                })
            _logger.info("[38.274] BOM Bloc 52 re-pointée core 1075 + habillage remonté.")
        except Exception:  # noqa: BLE001
            _logger.exception("[38.274] ré-étagement BOM Bloc échoué.")

    # 3. BOM VILO (53) : déplacer les ACCESSOIRES vers le moteur, re-pointer sur le
    #    core 1076, puis VIDER (vilo = rectif pure, aucune feuille d'apport).
    if vilo:
        try:
            for line in vilo.bom_line_ids:
                pid = line.product_id.id
                if pid in (CORE_VILO, KIT_VILO):
                    line.unlink()  # le core ne reste PAS : BOM vide ⇒ feuille au démontage
                    continue
                if root_has_product(pid):
                    line.unlink()
                else:
                    line.bom_id = BOM_ROOT
                    line.operation_id = False
            if vilo.product_id.id != CORE_VILO:
                vilo.product_id = CORE_VILO
            _logger.info("[38.274] BOM Vilo 53 re-pointée core 1076 + vidée (rectif pure).")
        except Exception:  # noqa: BLE001
            _logger.exception("[38.274] ré-étagement BOM Vilo échoué.")

    # 4. BOM SHORT-BLOC (51) : déplacer ses pièces vers le moteur (sauf Kit Bloc/Vilo,
    #    remplacés par les cores), passer phantom→normal (produit autonome d'unbuild).
    if short:
        try:
            for line in short.bom_line_ids:
                pid = line.product_id.id
                if pid in (KIT_BLOC, KIT_VILO):
                    continue  # remplacés par les cores (ajout étape 5), pas remontés tels quels
                if root_has_product(pid):
                    continue  # déjà au moteur (idempotent / doublon)
                # On COPIE vers le moteur (la BOM 51 doit GARDER ses lignes pour
                # l'unbuild du short-bloc acheté → on ne déplace pas, on duplique).
                Line.create({
                    "bom_id": BOM_ROOT, "product_id": pid,
                    "product_qty": line.product_qty, "optional": line.optional,
                })
            if short.type != "normal":
                short.type = "normal"
            _logger.info("[38.274] BOM Short-bloc 51 : pièces copiées au moteur + type=normal.")
        except Exception:  # noqa: BLE001
            _logger.exception("[38.274] traitement BOM Short-bloc échoué.")

    # 5. BOM MOTEUR (61) : retirer la ligne short-bloc, ajouter bloc core + vilo core.
    try:
        sb_lines = root.bom_line_ids.filtered(
            lambda l: l.product_id.id == SHORT_BLOC_PROD)
        if sb_lines:
            sb_lines.unlink()
        for core in (CORE_BLOC, CORE_VILO):
            if not root_has_product(core):
                Line.create({
                    "bom_id": BOM_ROOT, "product_id": core,
                    "product_qty": 1.0, "optional": False,
                })
        _logger.info("[38.274] BOM moteur 61 : short-bloc retiré, cores bloc+vilo ajoutés.")
    except Exception:  # noqa: BLE001
        _logger.exception("[38.274] ré-étagement BOM moteur 61 échoué.")

    # 6. Re-seed du routing moteur (force) + nullage operation_id des lignes 61
    #    (montage par défaut, content-driven) pour éviter un FK stale.
    try:
        root.bom_line_ids.write({"operation_id": False})
        root._engine_seed_operations(force=True)
        _logger.info("[38.274] routing moteur 61 re-seedé.")
    except Exception:  # noqa: BLE001
        _logger.exception("[38.274] re-seed routing moteur échoué.")

    # 7. Sous-OF in-flight : back-fill bloc/vilo sur les carriers (matching/garantie)
    #    déjà décomposés et portant la BOM 61 re-étagée. La culasse existante reste
    #    intouchée (_engine_create_rectif_subofs est idempotent : skip si un sous-OF
    #    non-cancel existe déjà pour la cible). On LOG la liste pour revue manuelle.
    try:
        carriers = env["engine.refurbish.order"].search([
            ("parent_refurbish_order_id", "=", False),
            ("bom_id", "=", BOM_ROOT),
            ("state", "not in", ("done", "cancel")),
        ])
        touched = []
        for carrier in carriers:
            # uniquement ceux dont le démontage est passé (sinon les sous-OF seront
            # créés naturellement au Go / au décompose).
            decompose_done = carrier.operation_ids.filtered(
                lambda o: o.operation_type == "decompose" and o.state == "done")
            if not decompose_done:
                continue
            try:
                created = carrier._engine_create_rectif_subofs()
                if created:
                    touched.append((carrier.name, created.mapped("refurbished_product_id.display_name")))
            except Exception:  # noqa: BLE001
                _logger.exception(
                    "[38.274] back-fill sous-OF échoué pour carrier %s.", carrier.name)
        if touched:
            _logger.warning(
                "[38.274] REVUE MANUELLE — sous-OF bloc/vilo (re)résolus sur "
                "carriers in-flight : %s", touched)
        else:
            _logger.info("[38.274] aucun carrier in-flight à back-filler.")
    except Exception:  # noqa: BLE001
        _logger.exception("[38.274] back-fill sous-OF in-flight échoué.")
