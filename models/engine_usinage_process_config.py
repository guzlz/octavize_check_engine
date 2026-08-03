# Part of Octavize CHECK ENGINE.
"""v19.0.33.0.109 — Configuration UI du process USINAGE par série moteur.

Augustin 2026-05-25 : l'admin métier doit pouvoir mapper sub_assembly →
modèle CQ Valo → workcenter rectif sans toucher au code. Permet de gérer
plusieurs séries moteur (M97.01, M96, etc.) avec des process distincts.

Pattern :
- 1 record `engine.usinage.process.config` par série moteur (`motor_serie_id`
  = product.template).
- N lignes `engine.usinage.process.config.line` par config, chacune
  associant un sub_assembly (bloc/culasse/vilebrequin/other) à :
    * un mode de matching pièce → catégories de produit + keywords name
    * un modèle CQ Valo (engine.control.template)
    * un workcenter rectif (mrp.workcenter)

Utilisation côté _ensure_usinage_production v2 (Phase D) :
  1. Lookup config par motor_serie_id du dossier.
  2. Pour chaque piece du dossier, find_line_for_product(piece.product_id)
     pour retourner la line de config qui matche (sub_assembly + cq_template
     + rectif_workcenter).
  3. Crée la MO + WO Valo / Sablage / Rectif <sub> / Prep Livraison.
"""

from odoo import _, api, fields, models


class EngineUsinageProcessConfig(models.Model):
    _name = "engine.usinage.process.config"
    _description = "Process Usinage — Configuration par série moteur"
    _order = "motor_serie_id, id"

    name = fields.Char(
        required=True,
        help="Libellé interne (ex: 'Process Usinage M97.01').",
    )
    motor_serie_id = fields.Many2one(
        "product.template",
        string="Série moteur",
        required=True,
        ondelete="cascade",
        index=True,
        help="Modèle moteur (product.template) auquel cette config s'applique.",
    )
    company_id = fields.Many2one(
        "res.company",
        string="Société",
        default=lambda self: self.env.company,
        index=True,
        required=True,
    )
    active = fields.Boolean(default=True)
    line_ids = fields.One2many(
        "engine.usinage.process.config.line",
        "config_id",
        string="Lignes de configuration",
    )
    notes = fields.Text(string="Notes")

    _sql_constraints = [
        (
            "uniq_motor_serie_per_company",
            "UNIQUE(motor_serie_id, company_id)",
            "Une seule configuration Process Usinage par série moteur et "
            "par société.",
        ),
    ]

    def _find_line_for_product(self, product):
        """Match une `product.product` reçue contre les lignes de config.

        Stratégie :
        1. Remonte product.categ_id → parent chain, match contre line.category_ids
           sur la première line.
        2. Fallback : match insensible casse sur line.name_keywords (split par
           virgule) contre product.name.

        Retourne le 1er match (ou empty recordset si aucun).
        """
        self.ensure_one()
        if not product:
            return self.env["engine.usinage.process.config.line"]
        # 1. Match par catégorie (remonte la chaîne).
        if product.categ_id:
            categ = product.categ_id
            while categ:
                hit = self.line_ids.filtered(
                    lambda l: categ.id in l.category_ids.ids
                )
                if hit:
                    return hit[:1]
                categ = categ.parent_id
        # 2. Match par keyword name.
        if product.name:
            name_lc = product.name.lower()
            for line in self.line_ids:
                keywords = (line.name_keywords or "").lower()
                for kw in keywords.split(","):
                    kw = kw.strip()
                    if kw and kw in name_lc:
                        return line
        return self.env["engine.usinage.process.config.line"]


class EngineUsinageProcessConfigLine(models.Model):
    _name = "engine.usinage.process.config.line"
    _description = "Process Usinage — Ligne (mapping sub-assembly)"
    _order = "config_id, sub_assembly, id"

    config_id = fields.Many2one(
        "engine.usinage.process.config",
        required=True,
        ondelete="cascade",
        index=True,
    )
    sub_assembly = fields.Selection(
        [
            ("bloc", "Bloc moteur"),
            ("culasse", "Culasse"),
            ("vilebrequin", "Vilebrequin"),
            ("other", "Autre (générique)"),
        ],
        string="Sous-ensemble",
        required=True,
        index=True,
    )
    category_ids = fields.Many2many(
        "product.category",
        string="Catégories produit",
        help="Si la catégorie de la pièce reçue (ou un parent) est dans cette "
             "liste, la pièce est traitée selon cette ligne.",
    )
    name_keywords = fields.Char(
        string="Mots-clés nom produit (fallback)",
        help="Mots-clés séparés par virgule (insensible à la casse), comparés "
             "au nom de la pièce si aucune catégorie n'a matché. "
             "Ex : 'culasse,cylinder head'.",
    )
    cq_template_id = fields.Many2one(
        "engine.control.template",
        string="Modèle CQ Valo",
        required=True,
        domain="[('control_type_id.code', '=', 'cq_valo_usinage')]",
        help="Modèle de contrôle qualité ouvert sur l'opération de valorisation "
             "de l'OF USINAGE de cette pièce.",
    )
    rectif_workcenter_id = fields.Many2one(
        "engine.workcenter",
        string="Poste Rectif",
        domain="[('code', '=', 'RECT')]",
        help="Poste affecté à l'opération de rectif de l'OF USINAGE pour cette "
             "pièce.",
    )
    description = fields.Char(
        string="Description",
        help="Libellé court repris sur les opérations créées (ex : 'Rectif "
             "Culasse Porsche M97.01').",
    )
