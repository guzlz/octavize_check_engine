"""engine.document.template — modèle simplifié v3.25-a (2026-05-15).

Refonte unifiée des triggers de génération de PDF :
  - 1 champ `trigger_event` Selection (dossier_state / control_session_validated /
    manual_only) au lieu du `trigger_dossier_state` Char libre.
  - 1 champ `trigger_value` Selection dynamique qui propose soit les codes
    engine.dossier.state, soit les ids engine.control.type, selon trigger_event.
  - Drop document_type, required_fields, type_usinage, sequence : champs
    jamais lus en production ou redondants. UI plus simple, code plus léger.

Tous les rapports métier sont configurables dans un menu unique (Réglages >
Document Templates) avec une seule logique de match côté generator.
"""
from odoo import api, fields, models


TRIGGER_EVENT_SELECTION = [
    ("dossier_state", "Changement d'état du dossier"),
    ("control_session_validated", "Validation d'un contrôle qualité"),
    ("manual_only", "Manuel uniquement"),
]


class EngineDocumentTemplate(models.Model):
    _name = "engine.document.template"
    _description = "Document Template"
    _order = "name"

    name = fields.Char(
        string="Nom",
        required=True,
        translate=True,
    )
    company_id = fields.Many2one(
        "res.company",
        string="Société",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    active = fields.Boolean(string="Actif", default=True)
    auto_generate = fields.Boolean(
        string="Génération automatique",
        default=True,
        help="Coché : le PDF est produit et classé dans les documents du "
             "dossier dès l'événement déclencheur. Décoché : impression "
             "manuelle uniquement.",
    )

    report_template_id = fields.Many2one(
        "ir.actions.report",
        string="Modèle QWeb",
        required=True,
        help="Rapport QWeb (ir.actions.report) à exécuter pour produire le PDF.",
    )

    trigger_event = fields.Selection(
        selection=TRIGGER_EVENT_SELECTION,
        string="Événement déclencheur",
        required=True,
        default="dossier_state",
        help="Événement qui génère le document : passage du dossier à un "
             "état donné, validation d'un contrôle qualité, ou manuel "
             "(aucun déclenchement auto). Précisé par le champ Valeur.",
    )
    trigger_value = fields.Selection(
        selection="_selection_trigger_value",
        string="Valeur",
        help="Selon l'événement choisi : code de l'état du dossier OU id "
             "du type de contrôle qualité.",
    )

    @api.model
    def _selection_trigger_value(self):
        """Liste dynamique pour trigger_value selon trigger_event courant.

        Côté form, le widget Selection appelle ce helper avec le record en
        cours dans le contexte. On lit le trigger_event du contexte par
        default_* (création) puis du field directement (édition).
        """
        event = self.env.context.get("default_trigger_event")
        if not event:
            # Fallback : on retourne l'union (états dossier + types contrôle)
            # pour que la value existante reste affichable. La vue est
            # responsable de filtrer visuellement via invisible/required.
            states = list(self.env["engine.dossier"]._fields["state"].selection)
            types = [
                (f"control:{t.id}", t.name)
                for t in self.env["engine.control.type"].sudo().search([])
            ]
            return states + types + [("all_control_types", "Tous types CQ")]
        if event == "dossier_state":
            return list(self.env["engine.dossier"]._fields["state"].selection)
        if event == "control_session_validated":
            types = self.env["engine.control.type"].sudo().search([])
            return (
                [("all_control_types", "Tous types CQ")]
                + [(f"control:{t.id}", t.name) for t in types]
            )
        return []
