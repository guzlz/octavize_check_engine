# -*- coding: utf-8 -*-
# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).

from odoo import api, fields, models, _


class EngineScanStep(models.Model):
    """Etape configurable du workflow scan-driven.

    Chaque scan QR moteur appele engine.scan.handler.scan(barcode) qui
    recherche dans cette table la 1ere etape active dont la condition
    matche le contexte (etat dossier + WO actifs), puis execute son
    action_type. Configurable en UI : Configuration > Atelier > Etapes
    de scan.

    Exemple sequence pour Matching :
      sequence=30  : barcode_type=motor + WO Demontage ready
                     -> action start_workorder (workcenter Demontage)
      sequence=40  : barcode_type=motor + WO Demontage progress
                     -> action finish_and_chain (open subassembly wizard,
                     finish demontage, start metrologie)
      etc.

    v19.0.38.168.0 (Lot D — nettoyage scan) : le code mort « chariot » a été
    retiré de ce modèle (valeur barcode_type='chariot', champ requires_chariot,
    action_type open_chariot_wizard/assign_chariot/open_cart_to_warehouse_wizard).
    Les chariots logiciels (stock.package custom) sont supprimés (v38.160) : ces
    options ne pouvaient plus jamais matcher. Le workflow scan complet sera
    recâblé en Inc 4 (sans chariot, gate présence par owner natif).
    """

    _name = "engine.scan.step"
    _description = "Étape de workflow scan"
    _order = "sequence, id"

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    description = fields.Text(
        help="Note interne : objectif de l'étape, contexte attendu.",
    )
    company_id = fields.Many2one(
        "res.company",
        string="Société",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )

    # Type de barcode scanne (filtre sur le scan entrant)
    # v19.0.38.168.0 (Lot D) — valeur 'chariot' RETIRÉE (stock.package chariot
    # supprimé v38.160, plus de QR chariot).
    barcode_type = fields.Selection(
        [
            ("motor", "QR moteur"),
            ("subassembly", "Barcode sous-ensemble (BL/CU/VL/IM/PI)"),
            ("piece", "Barcode pièce magasin"),
        ],
        default="motor",
        required=True,
        string="Type d'élément scanné",
    )

    # Contexte : flux concerne + condition sur l'etat
    type_of_filter = fields.Selection(
        [
            ("ALL", "Tous flux"),
            ("MATCHING", "MATCHING uniquement"),
            ("ES", "ES uniquement"),
            ("USINAGE", "USINAGE uniquement"),
            ("GARANTIE", "GARANTIE uniquement"),
        ],
        default="MATCHING",
        required=True,
        string="Flux",
    )

    # v19.0.38.168.0 (Lot D) — champ requires_chariot RETIRÉ (et sa branche
    # _step_matches) : le contexte de scan n'a plus jamais de clé 'chariot'
    # (stock.package chariot supprimé v38.160), donc le gate ne pouvait plus
    # jamais départager les étapes. Champ stocké → DROP COLUMN en migration.

    workcenter_state_filter = fields.Selection(
        [
            ("any", "Aucun filtre WO"),
            ("ready", "WO ciblé en ready"),
            ("progress", "WO ciblé en progress"),
            ("done", "WO ciblé done"),
        ],
        default="any",
        required=True,
        string="État du WO ciblé",
    )

    target_workcenter_id = fields.Many2one(
        "engine.workcenter",
        string="Poste ciblé",
        help="Poste dont l'état est vérifié par le filtre et sur lequel "
             "l'action (démarrer/terminer) s'applique.",
    )

    # Action a executer quand l'etape match
    # v19.0.38.168.0 (Lot D) — valeurs chariot RETIRÉES (wizards supprimés
    # Inc 2b) : open_chariot_wizard, assign_chariot, open_cart_to_warehouse_wizard.
    # Chaque valeur restante a un _action_<value> vivant dans engine.scan.handler.
    action_type = fields.Selection(
        [
            ("start_workorder", "Démarrer le WO ciblé"),
            ("finish_workorder", "Terminer le WO ciblé"),
            ("finish_and_start_next", "Terminer le WO ciblé + démarrer le suivant en chaîne"),
            ("open_subassembly_wizard", "Ouvrir wizard sous-ensembles à conserver"),
            ("validate_arrival_picking", "Valider l'arrivée magasin"),
            ("noop", "Pas d'action (étape de transition)"),
        ],
        default="start_workorder",
        required=True,
        string="Action",
    )

    next_workcenter_id = fields.Many2one(
        "engine.workcenter",
        string="Poste suivant (chaînage)",
        help="Pour finish_and_start_next : poste à démarrer après le finish.",
    )

    open_wizard_xml_id = fields.Char(
        string="Wizard XML ID",
        help="xml_id complet du wizard à ouvrir pour les actions de type "
             "« Ouvrir wizard ». Vide = wizard par défaut de l'action.",
    )

    # Resultat utilisateur (message flash)
    success_message = fields.Char(
        translate=True,
        help="Message affiché à l'opérateur en flash après exécution réussie.",
    )

    error_if_no_match = fields.Boolean(
        string="Erreur si aucun match",
        default=False,
        help="Coché : un scan sans étape correspondante lève une erreur, au "
             "lieu d'être ignoré silencieusement.",
    )
