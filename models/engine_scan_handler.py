# -*- coding: utf-8 -*-
# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).
"""Handler universel des scans QR/barcode.

Point d'entree unique appele par les 2 canaux de scan :
  1. App barcode native Odoo (stock_barcode, ecran plein ecran tablette) :
     EngineStockBarcodeController.main_menu(barcode) appelle scan(barcode,
     entry_point='native_barcode'). Pour rester en mode plein ecran, le
     handler retourne soit l'action picking/MO plein ecran natif (action
     compatible), soit un toast d'avertissement "ouvre le PC backend"
     (action incompatible type wizard).
  2. Popup Dashboard / form input backend : appelle scan(barcode,
     entry_point='backend_popup'). Tous les action_type sont supportes
     (open_wizard, formview, etc.).

Le handler resout le contexte (motor / chariot / subassembly), trouve
le 1er engine.scan.step actif qui matche, et execute son action_type.
Permet de modifier le workflow scan entierement via UI sans toucher
au code Python (cf. Plan dev/decision_barcode_app_2026-04-27.md).
"""

import logging

from odoo import api, fields, models, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class EngineScanHandler(models.TransientModel):
    _name = "engine.scan.handler"
    _description = "Dispatcher universel des scans"

    # Action types qui ouvrent un formulaire/wizard backend non adapte
    # au mode plein ecran natif stock_barcode. En entry_point='native_barcode'
    # ces action_type sont remplaces par un toast + action plein ecran
    # picking/MO actif via _get_active_operation_action(motor).
    # v19.0.38.160.0 (Lot 3b drop chariots) — 'open_chariot_wizard' et
    # 'open_cart_to_warehouse_wizard' RETIRÉS (wizards chariot supprimés).
    _NATIVE_INCOMPATIBLE_ACTION_TYPES = (
        "open_subassembly_wizard",
        "open_wizard",
    )

    @api.model
    def scan(self, barcode, entry_point="backend_popup"):
        """Point d'entree du scan. Retourne une action client Odoo
        (act_window pour ouvrir wizard, ou ir.actions.client pour flash).

        :param barcode: code-barre scanne (str)
        :param entry_point: 'backend_popup' (defaut, popup Dashboard ou
            form input backend) OU 'native_barcode' (controller
            stock_barcode plein ecran). En 'native_barcode' les action_type
            qui ouvrent des wizards backend sont remplaces par un toast
            d'avertissement + retombee sur l'ecran picking/MO plein ecran
            natif (cf. _get_active_operation_action).

        Le handler resout :
          1. Quel type d'element a ete scanne (motor / chariot / subassembly)
          2. Quel dossier / production / chariot est en jeu
          3. Quelle etape engine.scan.step matche le contexte
          4. Execution de l'action correspondante (adaptee au entry_point)
        """
        if not barcode:
            raise UserError(_("Aucun code-barres reçu."))

        ctx = self._resolve_scan_context(barcode)
        ctx["entry_point"] = entry_point
        step = self._find_matching_step(ctx)

        if not step:
            # Fallback : si aucune etape config ne match.
            # En native_barcode, on tente d'abord l'action plein ecran du
            # picking/MO actif via le motor (ergonomie tablette preservee).
            if entry_point == "native_barcode" and ctx.get("motor"):
                native_action = ctx["motor"]._get_active_operation_action()
                if native_action:
                    return native_action
            # Sinon retombee sur le formulaire dossier (backend).
            if ctx.get("dossier"):
                return ctx["dossier"].get_formview_action()
            raise UserError(_(
                "Aucune action configurée pour ce scan (barcode=%s, type=%s).\n"
                "Vérifiez la configuration : "
                "Configuration > Atelier > Étapes de scan."
            ) % (barcode, ctx.get("barcode_type", "?")))

        return self._execute_step(step, ctx)

    # ------------------------------------------------------------------
    # Resolution du contexte de scan
    # ------------------------------------------------------------------
    def _resolve_scan_context(self, barcode):
        """Identifie ce qui a ete scanne et retourne le contexte actif.

        Recherche dans l'ordre :
          - stock.lot.name == barcode + motor_model_id -> moteur identifie -> dossier actif
          - stock.lot.name == barcode (sans motor_model_id) -> sous-ensemble (BL/CU/VL/IM/PI)
        v3.11.18 : on n'utilise QUE lot.name (= VIN constructeur). Plus de lot.ref.
        v19.0.38.160.0 (Lot 3b drop chariots) — la résolution « QR chariot »
        (stock.package custom) est SUPPRIMÉE : plus de chariot logiciel. Le scan
        sera retravaillé en Inc 4 (réception / OF / pièces par owner natif).
        """
        ctx = {"barcode": barcode}

        Motor = self.env["stock.lot"]
        motor = Motor.search([("name", "=", barcode), ("motor_model_id", "!=", False)], limit=1)
        if motor:
            ctx["barcode_type"] = "motor"
            ctx["motor"] = motor
            # Dossier le plus recent NON terminal pour ce moteur.
            dossier = self.env["engine.dossier"].search([
                ("lot_id", "=", motor.id),
                ("state", "not in", ["livre", "archive", "refuse"]),
            ], order="create_date desc", limit=1)
            ctx["dossier"] = dossier
            if dossier:
                # v19.0.38.256.0 — carrier (pas le dernier sous-OF, id desc).
                ctx["preof"] = dossier._engine_carrier_ofs()[:1]
            return ctx

        Lot = self.env["stock.lot"]
        lot = Lot.search([
            ("name", "=", barcode),
            ("motor_model_id", "=", False),
        ], limit=1)
        if lot:
            ctx["barcode_type"] = "subassembly"
            ctx["lot"] = lot
            return ctx

        ctx["barcode_type"] = "unknown"
        return ctx

    # ------------------------------------------------------------------
    # Selection de l'etape qui matche
    # ------------------------------------------------------------------
    def _find_matching_step(self, ctx):
        Step = self.env["engine.scan.step"]
        steps = Step.search([("active", "=", True)])
        for step in steps:
            if not self._step_matches(step, ctx):
                continue
            return step
        return False

    def _step_matches(self, step, ctx):
        # Filtre type barcode
        if step.barcode_type != ctx.get("barcode_type"):
            return False
        # Filtre flux (type_OF)
        dossier = ctx.get("dossier")
        if step.type_of_filter != "ALL":
            if not dossier or dossier.type_OF != step.type_of_filter:
                return False
        # v19.0.38.168.0 (Lot D) — gate « requires_chariot » RETIRÉ : le contexte
        # de scan n'a plus jamais de clé 'chariot' (stock.package chariot supprimé
        # v38.160), la branche était morte (champ requires_chariot droppé du modèle).
        # Filtre etat WO cible
        if step.workcenter_state_filter != "any":
            preof = ctx.get("preof")
            if not preof or not step.target_workcenter_id:
                return False
            wos = preof.operation_ids.filtered(
                lambda w: w.workcenter_id == step.target_workcenter_id
            )
            if not wos:
                return False
            if not any(w.state == step.workcenter_state_filter for w in wos):
                return False
        return True

    # ------------------------------------------------------------------
    # Execution de l'action
    # ------------------------------------------------------------------
    def _execute_step(self, step, ctx):
        action_type = step.action_type
        entry_point = ctx.get("entry_point", "backend_popup")

        # Plein ecran natif vs wizard backend : si le scan est entre par
        # l'app barcode native ET l'action_type ouvre un wizard backend,
        # on n'execute pas l'action (l'operateur sortirait du mode plein
        # ecran sans pouvoir saisir le wizard). On affiche un toast et on
        # retombe sur l'ecran picking/MO actif natif.
        if (
            entry_point == "native_barcode"
            and action_type in self._NATIVE_INCOMPATIBLE_ACTION_TYPES
        ):
            return self._native_incompatible_response(step, ctx)

        method_name = f"_action_{action_type}"
        method = getattr(self, method_name, None)
        if not method:
            raise UserError(_(
                "Action non implementee : %s (etape '%s')."
            ) % (action_type, step.name))
        result = method(step, ctx)
        if step.success_message:
            _logger.info("Scan step '%s' OK : %s", step.name, step.success_message)
            # Si l'action retourne une act_window classique (pas un wizard),
            # on injecte la notification dans le context. Un toast natif Odoo
            # peut etre affiche cote client si l'action retourne plutot une
            # display_notification — mais l'API Odoo ne le permet qu'en
            # remplacement de l'action (pas en complement). On stocke donc
            # le success_message dans le context du retour pour log/debug.
            if isinstance(result, dict):
                ctx_msg = result.setdefault("context", {})
                if isinstance(ctx_msg, dict):
                    ctx_msg["scan_success_message"] = step.success_message
            # Pour un retour simple (action_type=noop), on construit une
            # notification visible directement.
            if not isinstance(result, dict) or result.get("type") == "ir.actions.act_window_close":
                return {
                    "type": "ir.actions.client",
                    "tag": "display_notification",
                    "params": {
                        "type": "success",
                        "title": _("Scan OK"),
                        "message": step.success_message,
                        "sticky": False,
                        "next": result if isinstance(result, dict) else {"type": "ir.actions.act_window_close"},
                    },
                }
        return result

    def _action_noop(self, step, ctx):
        # Ne fait rien, juste un retour adapte au entry_point.
        return self._default_followup_action(ctx)

    def _default_followup_action(self, ctx):
        """Retourne l'action de suivi adaptee au entry_point.

        En entry_point='native_barcode' (app barcode plein ecran), retombe
        sur l'ecran picking/MO actif natif via motor._get_active_operation_action()
        pour preserver l'ergonomie tablette. En entry_point='backend_popup',
        retourne le formview dossier classique.
        """
        if ctx.get("entry_point") == "native_barcode":
            motor = ctx.get("motor")
            if motor:
                native_action = motor._get_active_operation_action()
                if native_action:
                    return native_action
        if ctx.get("dossier"):
            return ctx["dossier"].get_formview_action()
        return {"type": "ir.actions.act_window_close"}

    # v19.0.38.160.0 (Lot 3b drop chariots) — _action_open_chariot_wizard +
    # _action_assign_chariot SUPPRIMÉS : ils ouvraient/affectaient un chariot
    # logiciel (stock.package custom, wizard supprimé). Plus de chariot logiciel.

    def _action_start_workorder(self, step, ctx):
        wo = self._target_wo(step, ctx)
        if not wo:
            raise UserError(_("Aucun WO cible pour démarrer."))
        if wo.state == "progress":
            return self._default_followup_action(ctx)
        wo.button_start()
        return self._default_followup_action(ctx)

    def _action_finish_workorder(self, step, ctx):
        wo = self._target_wo(step, ctx)
        if not wo:
            raise UserError(_("Aucun WO cible pour terminer."))
        if wo.state != "progress":
            raise UserError(_(
                "Le WO %s n'est pas en cours (state=%s)."
            ) % (wo.name, wo.state))
        finish_result = wo.button_finish()
        # button_finish peut retourner une action wizard (ex. wizard photo
        # CQ Pre-OF a la fin du WO3, wizard photo CQ Valo a la fin du WO5).
        # On propage cette action au lieu de retourner le formview dossier
        # — sauf en native_barcode ou un wizard backend casserait le mode
        # plein ecran : dans ce cas on retombe sur l'ecran natif via le
        # _default_followup_action.
        if (
            isinstance(finish_result, dict)
            and finish_result.get("type") == "ir.actions.act_window"
            and ctx.get("entry_point") != "native_barcode"
        ):
            return finish_result
        return self._default_followup_action(ctx)

    def _action_finish_and_start_next(self, step, ctx):
        # Termine le WO cible puis demarre le WO sur next_workcenter_id
        # en chaine. Utilise pour l'auto-chain Demontage -> Metrologie.
        wo_current = self._target_wo(step, ctx)
        if not wo_current:
            raise UserError(_("Aucun WO cible pour terminer."))
        finish_result = None
        if wo_current.state == "progress":
            finish_result = wo_current.button_finish()
        if step.next_workcenter_id and ctx.get("preof"):
            wo_next = ctx["preof"].operation_ids.filtered(
                lambda w: w.workcenter_id == step.next_workcenter_id
            )[:1]
            if wo_next and wo_next.state == "ready":
                wo_next.button_start()
        # Propager le wizard du button_finish s'il y en a un (backend uniquement)
        if (
            isinstance(finish_result, dict)
            and finish_result.get("type") == "ir.actions.act_window"
            and ctx.get("entry_point") != "native_barcode"
        ):
            return finish_result
        return self._default_followup_action(ctx)

    def _action_validate_arrival_picking(self, step, ctx):
        """Réception magasin : le magasinier scanne le QR chariot à l'arrivée du
        chariot au magasin (après sablage).

        v19.0.38.25.0 — délègue à engine.dossier.action_validate_magasin_arrival
        (logique UNIFIÉE : valide le picking pending sablage→magasin + pose le
        flag engine_magasin_arrived + dossier.state magasin_reception_validee).
        Un seul point de vérité, partagé avec le bouton dashboard « Valider
        l'arrivée ». Idempotent (no-op si déjà réceptionné)."""
        dossier = ctx.get("dossier")
        if not dossier:
            raise UserError(_("Aucun dossier identifié pour ce scan."))
        dossier.action_validate_magasin_arrival()
        return self._default_followup_action(ctx)

    # v19.0.38.160.0 (Lot 3b drop chariots) — _action_open_cart_to_warehouse_wizard
    # SUPPRIMÉ : il ouvrait le wizard transfert « chariot extraction → magasin »
    # (lecture chariot_type/state sur stock.package, wizard supprimé). Plus de
    # chariot logiciel.

    def _action_open_subassembly_wizard(self, step, ctx):
        # Sprint 14 P0 (Augustin 2026-04-29) — wizard subassembly_keep supprimé
        # (clean slate). Le verdict démontage est maintenant géré par le wizard
        # `engine.disassembly.verdict.wizard` ouvert post-Pass natif sur les
        # quality.check (cf. quality_check.py do_pass override).
        # Cette method est conservée pour compat avec les engine.scan.step
        # qui ont action_type='open_subassembly_wizard' — fallback noop.
        return self._default_followup_action(ctx)

    # ------------------------------------------------------------------
    # Routage natif plein ecran : action incompatible -> toast + fallback
    # ------------------------------------------------------------------
    def _native_incompatible_response(self, step, ctx):
        """En entry_point='native_barcode', un scan_step.action_type
        incompatible (open_*_wizard) ne peut pas s'executer en plein ecran.

        Strategie : retourner un display_notification warning qui invite
        l'operateur a poursuivre depuis le PC backend, ET enchainer sur
        l'ouverture de l'ecran picking/MO actif natif (via 'next') pour
        ne pas bloquer l'app barcode.
        """
        motor = ctx.get("motor")
        next_action = (
            motor._get_active_operation_action() if motor else False
        ) or {"type": "ir.actions.act_window_close"}
        message = step.success_message or _(
            "Cette etape doit etre validee depuis l'ecran PC backend "
            "(saisie detaillee non disponible en plein ecran)."
        )
        _logger.info(
            "Scan native_barcode : action_type %s incompatible plein ecran "
            "pour step '%s', toast + fallback ecran natif.",
            step.action_type,
            step.name,
        )
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "warning",
                "title": _("Action a poursuivre sur PC"),
                "message": message,
                "sticky": True,
                "next": next_action,
            },
        }

    # ------------------------------------------------------------------
    # Utilitaires
    # ------------------------------------------------------------------
    def _target_wo(self, step, ctx):
        preof = ctx.get("preof")
        if not preof or not step.target_workcenter_id:
            return False
        wos = preof.operation_ids.filtered(
            lambda w: w.workcenter_id == step.target_workcenter_id
        )
        return wos[:1]
