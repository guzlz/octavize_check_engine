# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).
"""Modele d'agregation pour le Dashboard CHECK ENGINE (Plan 05).

Jobs 1-7 : infrastructure + alertes + cartes dossier + ES + Usinage +
Garantie + recherche globale + scan barcode + drawer settings.
"""

import json
import logging
import hashlib

from odoo import _, api, fields, models
from odoo.exceptions import UserError


_logger = logging.getLogger(__name__)


# Mapping state engine.dossier -> macro bucket affiche dans le bandeau KPI
# (cf. Plan 05 section 2.2 et 2.3 : Valo / Magasin / Rectif / Fab / Sortie)
STATE_TO_BUCKET = {
    "accueil": "valorisation",
    "devis": "valorisation",
    "prise_en_charge": "valorisation",
    "demontage": "valorisation",
    "cq_demontage": "valorisation",
    "attente_client": "valorisation",
    "sablage": "magasin",
    "cq_valorisation": "magasin",
    "magasin": "magasin",
    "rectification": "rectification",
    "assemblage": "fabrication",
    "cq_final": "fabrication",
    "pret_livrer": "sortie",
    "livre": "sortie",
    "archive": "sortie",
    "refuse": "sortie",
}

ACTIVE_STATES = (
    "accueil", "devis", "devis_confirme", "acompte", "acompte_paye",
    "prise_en_charge", "reception_faite", "demontage_planifie",
    "demontage", "cq_demontage", "attente_client",
    "sablage", "cq_valorisation", "magasin", "rectification",
    "assemblage", "cq_final", "pret_livrer",
)

TAB_TO_TYPE_OF = {
    "matching": "MATCHING",
    "es": "ES",
    "usinage": "USINAGE",
    "garantie": "GARANTIE",
}

# v19.0.38.252.0 (Augustin — « vérifie que tout soit bien branché ») —
# RÉALIGNEMENT COMPLET : les enfants doivent être EXACTEMENT les ids des
# sous-onglets/filtres des composants JS (sub_*.js), sinon : chips sans
# pastille (clé introuvable), mark-read sur un scope fantôme (badge collé),
# et badge primaire alimenté par des scopes que l'UI ne vide jamais.
# Audit 2026-06-10 : magasin (approvisionnement/pieces_diverses = onglets
# morts), demontage (all/demo/sand = anciens filtres), usinage
# (par_operation/unifie = vues mortes), assemblage (états recalés),
# logistique (envois/retards → a_livrer/expedition_en_cours).
DASHBOARD_NOTIFICATION_CHILDREN = {
    "commercial": ("matching", "es", "garantie", "usinage"),
    "demontage": ("planifie", "diag_en_cours", "sablage_en_cours", "a_livrer"),
    # mon_stock = consultation pure → pas de pastille.
    # v19.0.38.282.0 — reception_fournisseurs (pièces achetées) rapatrié de logistique.
    "magasin": ("reception_fournisseurs", "transferts_entrants", "transferts_sortants", "achats"),
    "usinage": ("planifie", "en_cours", "a_livrer"),
    "assemblage": ("planifie", "en_cours", "a_livrer"),
    "logistique": ("a_recevoir", "a_livrer", "expedition_en_cours"),
    # v19.0.33.0.153 (Augustin 2026-05-26) — Dir prod ne notifie QUE sur
    # ce qui réclame son intervention propre : dossiers à planifier (activité
    # "À planifier" ouverte). PAS un agrégat du contenu Magasin / Démontage /
    # Usinage (= notifications miroir des autres acteurs, parasites).
    # planning / reassort_moteurs / of_bloques = consultation → pas de pastille.
    "direction_production": ("a_planifier",),
}


class EngineDashboard(models.AbstractModel):
    _name = "engine.dashboard"
    _description = "Agregation des donnees du Dashboard CHECK ENGINE"

    # ----------------------------------------------------------------
    # Point d'entree principal
    # ----------------------------------------------------------------
    @api.model
    def get_dashboard_data(self, tab="general", filters=None):
        """Retourne le payload complet attendu par DashboardApp.

        :param str tab: 'general' | 'matching' | 'es' | 'usinage' | 'garantie'
        :param dict filters: filtres optionnels (reserve aux jobs suivants)
        :rtype: dict
        """
        filters = filters or {}
        domain = self._build_domain(tab, filters)
        return {
            "tab": tab,
            "tab_counts": self._compute_tab_counts(),
            "kpis": self._compute_kpis(tab, filters),
            "stage_buckets": self._compute_stage_buckets(tab, filters),
            "alerts": self._get_alerts(domain),
            "recent_dossiers": self._get_recent_dossiers(domain, limit=30),
            "settings": self._get_dashboard_settings(),
            # v19.0.38.56.0 — liste ORDONNÉE des statuts dossier (sélection
            # engine.dossier.state) pour le Kanban commerce : une colonne par
            # statut réel, AUCUNE agrégation par macro-phase (Augustin).
            "dossier_states": [
                {"key": key, "label": label}
                for key, label in self.env["engine.dossier"]
                ._fields["state"]._description_selection(self.env)
            ],
            # v19.0.38.58.0 — couleurs des flux depuis la charte engine.report.color
            # (source unique éditable par le client). Injectées en variables CSS
            # --grev-* sur la racine du dashboard → cartes/pastilles dynamiques.
            "flow_colors": {
                k.lower(): v
                for k, v in self.env["engine.report.color"]._color_map().items()
            },
        }

    @api.model
    def get_flow_colors(self):
        """v19.0.39.x — couleurs des flux (charte engine.report.color, éditable
        client), clés lower (matching/es/usinage/garantie/magasin_batch).

        Appelé une fois par le shell (DashboardShell) au démarrage pour poser les
        variables CSS --grev-* sur la racine commune → les bordures gauche de flux
        (.flow-*) de tous les sous-dashboards suivent la charte. Léger (1 search
        sur ~5 enregistrements)."""
        return {
            k.lower(): v
            for k, v in self.env["engine.report.color"]._color_map().items()
        }

    # ----------------------------------------------------------------
    # Plan 05 — Shell multi-dashboards : dispatch unifie
    # ----------------------------------------------------------------
    @api.model
    def get_sub_dashboard_payload(self, sub_dashboard, filters=None):
        """Point d'entree unique pour le shell multi-dashboards (Plan 05).

        Refonte 2026-05-02 : passage de 5 a 7 sous-dashboards alignes sur les
        secteurs reels de l'atelier (Augustin dashboard.md §critique).
        """
        filters = filters or {}
        handlers = {
            "commercial": self._get_commercial_payload,
            "demontage":  self._get_demontage_payload,
            "magasin":    self._get_magasin_payload,
            "usinage":    self._get_usinage_payload,
            "assemblage": self._get_assemblage_payload,
            "logistique": self._get_logistique_payload,
            "direction":  self._get_direction_payload,
            "direction_production": self._get_direction_production_payload,
            # v19.0.30.0.19 Sprint Costing E2E Phase 4 : nouveau sub-dashboard
            # Rentabilité (Dir prod + Dir Gen).
            "rentabilite": self._get_rentabilite_payload,
            # Alias retro-compatibilite (ancien shell pre-refonte)
            "atelier":    self._get_demontage_payload,
            "reception":  self._get_logistique_payload,
        }
        handler = handlers.get(sub_dashboard)
        if not handler:
            return {"error": "Unknown sub_dashboard: %s" % sub_dashboard}
        payload = handler(filters)
        # v19.0.39.x — couleurs des flux (charte engine.report.color, éditable
        # client) injectées dans TOUS les sous-dashboards de façon centralisée :
        # le shell les pose en variables CSS --grev-* sur la racine commune
        # (grev-dash-shell) → les bordures gauche de flux (.flow-*) des cartes
        # d'OF / d'opération suivent la charte partout. Clés lower (matching/es/
        # usinage/garantie/magasin_batch), alignées sur les valeurs `flow`.
        if isinstance(payload, dict) and "flow_colors" not in payload:
            payload["flow_colors"] = {
                k.lower(): v
                for k, v in self.env["engine.report.color"]._color_map().items()
            }
        return payload

    # ----------------------------------------------------------------
    # Notifications dashboard lu/non-lu
    # ----------------------------------------------------------------
    @api.model
    def get_dashboard_notifications(self):
        """Retourne les pastilles non lues par onglet et sous-onglet.

        Refonte 2026-05-03 (Augustin) : le count est maintenant base sur
        le nombre d'elements element-level non lus dans le scope, et non
        plus sur un fingerprint global. Coherent avec les pastilles
        affichees sur chaque card.

        - Pastille primary = somme des count enfants (peut depasser 1)
        - Pastille chip enfant = nombre d'elements non lus dans le scope
        """
        child_payload = {}
        for primary, children in DASHBOARD_NOTIFICATION_CHILDREN.items():
            child_payload[primary] = {}
            for child in children:
                scope = "%s.%s" % (primary, child)
                count = self._scope_unread_count(scope)
                child_payload[primary][child] = {
                    "scope": scope,
                    "unread": count > 0,
                    "count": count,
                    "item_count": count,
                }

        primary_payload = {}
        for primary, children in DASHBOARD_NOTIFICATION_CHILDREN.items():
            total = sum(child_payload[primary][c]["count"] for c in children)
            primary_payload[primary] = {
                "scope": primary,
                "unread": total > 0,
                "count": total,
                "item_count": total,
            }

        return {"primary": primary_payload, "children": child_payload}

    @api.model
    def mark_dashboard_notifications_read(self, scopes):
        for scope in self._expand_notification_scopes(scopes):
            fingerprint, item_count = self._notification_fingerprint(scope)
            state = self._get_or_create_notification_state(scope, fingerprint)
            state.write({
                "fingerprint": fingerprint,
                "last_seen_date": fields.Datetime.now(),
            })
        return self.get_dashboard_notifications()

    # ----------------------------------------------------------------
    # Element-level read state (Augustin 2026-05-03 — pastilles cards)
    # ----------------------------------------------------------------
    @api.model
    def _unread_record_ids(self, model_name, record_ids):
        """Retourne le set des ids non-lus pour un model + liste d'ids.

        Un record est non-lu si :
          - L'utilisateur ne l'a jamais vu (pas d'entree dans
            engine.dashboard.element.read.state)
          - OU son write_date a evolue depuis last_seen_write_date
        """
        if not record_ids:
            return set()
        if model_name not in self.env:
            return set()
        Model = self.env[model_name]
        records = Model.browse(list(record_ids)).exists()
        if not records:
            return set()
        write_dates = {r.id: (r.write_date or r.create_date) for r in records}
        State = self.env["engine.dashboard.element.read.state"].sudo()
        states = State.search([
            ("user_id", "=", self.env.uid),
            ("res_model", "=", model_name),
            ("res_id", "in", records.ids),
        ])
        states_by_id = {s.res_id: s for s in states}
        unread = set()
        for rid in records.ids:
            st = states_by_id.get(rid)
            if not st:
                unread.add(rid)
                continue
            wd = write_dates.get(rid)
            if wd and st.last_seen_write_date and wd > st.last_seen_write_date:
                unread.add(rid)
                continue
            if wd and not st.last_seen_write_date:
                unread.add(rid)
        return unread

    @api.model
    def _annotate_unread(self, items, model_name, id_key="id"):
        """In-place : ajoute la cle `unread: bool` sur chaque dict de la
        liste `items` selon l'etat lu/non-lu de l'enregistrement
        correspondant pour l'utilisateur courant.

        Helper a utiliser en fin de chaque payload pour ajouter les
        pastilles d'element. Retourne la liste pour chainage.
        """
        if not items:
            return items
        ids = [it.get(id_key) for it in items if it.get(id_key)]
        unread_set = self._unread_record_ids(model_name, ids)
        for it in items:
            rid = it.get(id_key)
            it["unread"] = rid in unread_set
        return items

    @api.model
    def mark_elements_read(self, elements):
        """Marque comme lus les enregistrements passes.

        :param list elements: liste de dicts {"model": str, "id": int}
        :return: True

        Idempotent : cree les `engine.dashboard.element.read.state`
        manquants ou met a jour ceux existants. Stocke le `write_date`
        courant de l'enregistrement pour pouvoir re-marquer en non-lu
        si modifie ulterieurement.
        """
        if not elements:
            return True
        State = self.env["engine.dashboard.element.read.state"].sudo()
        user_id = self.env.uid
        now = fields.Datetime.now()

        by_model = {}
        for e in elements:
            if not e or not e.get("model") or not e.get("id"):
                continue
            by_model.setdefault(e["model"], []).append(e["id"])

        for model_name, ids in by_model.items():
            if model_name not in self.env:
                continue
            Model = self.env[model_name]
            records = Model.browse(ids).exists()
            if not records:
                continue
            write_dates = {r.id: (r.write_date or r.create_date or now) for r in records}
            existing = State.search([
                ("user_id", "=", user_id),
                ("res_model", "=", model_name),
                ("res_id", "in", records.ids),
            ])
            existing_by_id = {s.res_id: s for s in existing}
            to_create = []
            for rid in records.ids:
                wd = write_dates[rid]
                if rid in existing_by_id:
                    existing_by_id[rid].write({
                        "last_seen_date": now,
                        "last_seen_write_date": wd,
                    })
                else:
                    to_create.append({
                        "user_id": user_id,
                        "res_model": model_name,
                        "res_id": rid,
                        "last_seen_date": now,
                        "last_seen_write_date": wd,
                    })
            if to_create:
                State.create(to_create)
        return True

    @api.model
    def _scope_unread_count(self, scope):
        """Compte le nombre d'elements non-lus dans le scope.

        Utilise `_notification_scope_parts` pour determiner le model +
        domain, puis applique le filtre unread element-level. Remplace
        l'ancien fingerprint-based count (qui ne reflete que la diff
        agregee, pas le nombre reel d'elements non lus).
        """
        try:
            parts = self._notification_scope_parts(scope)
        except Exception:
            return 0
        total = 0
        for part in parts:
            model_name = part.get("model")
            domain = part.get("domain")
            if not model_name or not domain:
                continue
            if model_name not in self.env:
                continue
            Model = self.env[model_name]
            records = Model.search(domain)
            if not records:
                continue
            unread = self._unread_record_ids(model_name, records.ids)
            total += len(unread)
        return total

    @api.model
    def _expand_notification_scopes(self, scopes):
        if isinstance(scopes, str):
            scopes = [scopes]
        expanded = []
        for scope in scopes or []:
            if scope in DASHBOARD_NOTIFICATION_CHILDREN:
                expanded.extend(
                    "%s.%s" % (scope, child)
                    for child in DASHBOARD_NOTIFICATION_CHILDREN[scope]
                )
            else:
                expanded.append(scope)
        return [s for s in expanded if "." in s]

    @api.model
    def _ensure_notification_baseline(self, all_scopes, child_payload):
        existing = self.env["engine.dashboard.notification.state"].sudo().search([
            ("user_id", "=", self.env.uid),
            ("scope", "in", all_scopes),
        ]).mapped("scope")
        missing = set(all_scopes) - set(existing)
        for primary, children in child_payload.items():
            for child, payload in children.items():
                scope = "%s.%s" % (primary, child)
                if scope in missing:
                    self._get_or_create_notification_state(scope, payload["fingerprint"])

    @api.model
    def _notification_scope_state(self, scope):
        fingerprint, item_count = self._notification_fingerprint(scope)
        state = self.env["engine.dashboard.notification.state"].sudo().search([
            ("user_id", "=", self.env.uid),
            ("scope", "=", scope),
        ], limit=1)
        unread = bool(state and state.fingerprint != fingerprint)
        return {
            "scope": scope,
            "fingerprint": fingerprint,
            "unread": unread,
            "count": 1 if unread else 0,
            "item_count": item_count if unread else 0,
        }

    @api.model
    def _get_or_create_notification_state(self, scope, fingerprint):
        State = self.env["engine.dashboard.notification.state"].sudo()
        state = State.search([
            ("user_id", "=", self.env.uid),
            ("scope", "=", scope),
        ], limit=1)
        if not state:
            state = State.create({
                "user_id": self.env.uid,
                "scope": scope,
                "fingerprint": fingerprint,
                "last_seen_date": fields.Datetime.now(),
            })
        return state

    @api.model
    def _notification_fingerprint(self, scope):
        parts = []
        total = 0
        for part in self._notification_scope_parts(scope):
            model_name = part["model"]
            domain = part["domain"]
            watched_fields = part.get("fields", ())
            Model = self.env[model_name]
            count = Model.search_count(domain)
            parts.append({
                "model": model_name,
                "count": count,
                "max_id": (Model.search(domain, order="id desc", limit=1).id or 0) if count else 0,
                "groups": self._notification_group_signature(Model, domain, watched_fields)
                if count else [],
            })
            total += count
        raw = json.dumps(parts, sort_keys=True)
        return hashlib.sha1(raw.encode("utf-8")).hexdigest(), total

    @api.model
    def _notification_group_signature(self, Model, domain, watched_fields):
        """Signature agregee : creation d'item + repartition des statuts metier.

        On exclut volontairement `write_date`, quantites, notes, responsables,
        chatter et autres champs techniques pour eviter les pastilles
        aleatoires. La signature ne materialise pas chaque record du domaine.
        """
        groupby = [field_name for field_name in watched_fields if field_name in Model._fields]
        if not groupby:
            return []
        rows = Model.read_group(
            domain,
            ["id:count"] + groupby,
            groupby,
            lazy=False,
        )
        groups = []
        for row in rows:
            groups.append({
                "count": row.get("__count") or row.get("id_count") or 0,
                "values": {
                    field_name: self._notification_group_value(row.get(field_name))
                    for field_name in groupby
                },
            })
        return sorted(groups, key=lambda item: json.dumps(item, sort_keys=True, default=str))

    @api.model
    def _notification_group_value(self, value):
        if hasattr(value, "ids"):
            return value.ids
        if isinstance(value, tuple):
            return list(value)
        if isinstance(value, list):
            return value
        return value

    @api.model
    def _notification_scope_parts(self, scope):
        if scope.startswith("commercial."):
            tab = scope.split(".", 1)[1]
            # Augustin 2026-05-03 : on retire le filtre state in ACTIVE_STATES
            # ici aussi (cf decision metier "tous les etats tout le temps").
            # Les dossiers archives sont deja exclus via active=True par
            # defaut Odoo.
            return [{
                "model": "engine.dossier",
                "domain": self._build_domain(tab, {}),
                "fields": ("state", "type_OF", "active"),
            }]
        if scope.startswith("demontage."):
            return [{
                "model": "engine.refurbish.operation",
                "domain": self._notification_demontage_domain(scope.split(".", 1)[1]),
                "fields": ("state", "workcenter_id", "requires_customer_approval", "requires_warehouse_arrival"),
            }]
        # v19.0.38.252.0 (Augustin — réalignement complet) : domaines
        # STRICTEMENT alignés sur ce qui est réellement affiché dans chaque
        # sous-onglet (règle anti-pastille-fantôme du 2026-05-03). Les scopes
        # morts magasin.overview / magasin.construct / magasin.approvisionnement
        # / magasin.pieces_diverses sont SUPPRIMÉS (onglets disparus).
        if scope.startswith("magasin."):
            sub = scope.split(".", 1)[1]
            company = self.env.company
            if sub == "reception_fournisseurs":
                # v19.0.38.282.0 — miroir de _get_magasin_reception_fournisseurs_cards :
                # réceptions de pièces achetées (incoming + purchase) en attente.
                return [{
                    "model": "stock.picking",
                    "domain": [
                        ("picking_type_id.code", "=", "incoming"),
                        ("purchase_id", "!=", False),
                        ("state", "in", ["draft", "confirmed", "assigned",
                                         "partially_available", "waiting"]),
                        ("company_id", "=", company.id),
                    ],
                    "fields": ("state",),
                }]
            if sub == "achats":
                # Vue native purchase encastrée : la pastille ne suit que les
                # RFQ en attente (draft/sent) — une commande confirmée sort du
                # scope (cf leçon v38.141 : pastille collée sinon, car la vue
                # native ne marque jamais d'éléments lus).
                return [{
                    "model": "purchase.order",
                    "domain": [("state", "in", ["draft", "sent"]),
                               ("company_id", "=", company.id)],
                    "fields": ("state",),
                }]
            if sub in ("transferts_entrants", "transferts_sortants"):
                # Miroir de _get_magasin_transferts_a_valider_cards : transferts
                # internes en attente d'un magasinier, séparés par direction
                # (entrant = destination sous le magasin ; sortant = le reste).
                magasin = company.engine_location_magasin_id
                base = [
                    ("picking_type_id.code", "=", "internal"),
                    ("state", "in", ["assigned", "confirmed"]),
                    "|", "|",
                    ("dossier_id", "!=", False),
                    ("move_ids.engine_refurbish_order_id", "!=", False),
                    ("engine_is_magasin_manual", "=", True),
                    ("company_id", "=", company.id),
                ]
                if not magasin:
                    return [{"model": "stock.picking", "domain": base,
                             "fields": ("state",)}] if sub == "transferts_entrants" else []
                under_ids = self.env["stock.location"].search(
                    [("id", "child_of", magasin.id)]).ids
                direction = (
                    [("location_dest_id", "in", under_ids)]
                    if sub == "transferts_entrants"
                    else [("location_dest_id", "not in", under_ids)]
                )
                return [{
                    "model": "stock.picking",
                    "domain": base + direction,
                    "fields": ("state",),
                }]
            return []
        if scope.startswith("assemblage."):
            # Miroir des filtres réels de sub_assemblage (planifie / en_cours /
            # a_livrer) sur les ÉTATS dossier de _get_assemblage_payload.
            sub = scope.split(".", 1)[1]
            state_filter = {
                "planifie": [
                    "demontage_planifie", "demontage", "controle_valorisation",
                    "cq_demontage", "cq_valorisation", "attente_client",
                    "sablage", "magasin", "magasin_reception_validee",
                    "rectification", "prep_assemblage",
                ],
                "en_cours": ["assemblage", "cq_final"],
                "a_livrer": ["pret_livrer"],
            }
            states = state_filter.get(sub, [])
            if not states:
                return []
            return [{
                "model": "engine.dossier",
                "domain": [("state", "in", states), ("active", "=", True)],
                "fields": ("state",),
            }]
        if scope.startswith("usinage."):
            # Miroir des vues réelles de sub_usinage (planifie / en_cours /
            # a_livrer) sur les WO du poste rectif (_get_usinage_payload).
            sub = scope.split(".", 1)[1]
            wc_ids = self._resolve_workcenter_ids(["usin"]) or [0]
            base = [
                "|", ("refurbish_order_id.lot_id", "!=", False),
            ("refurbish_order_id.workflow_type", "=", "magasin_batch"),
                ("workcenter_id", "in", wc_ids),
            ] + self._dashboard_active_mo_domain()
            if sub == "planifie":
                extra = [("state", "=", "ready"),
                         ("refurbish_order_id.state", "in",
                          ["confirmed", "in_progress"])]
            elif sub == "en_cours":
                extra = [("state", "=", "progress"), ("date_start", "!=", False)]
            elif sub == "a_livrer":
                extra = [("state", "=", "done"),
                         ("refurbish_order_id.dossier_id.state", "in",
                          ["prep_assemblage"])]
            else:
                return []
            return [{
                "model": "engine.refurbish.operation",
                "domain": base + extra,
                "fields": ("state", "workcenter_id"),
            }]
        if scope.startswith("logistique."):
            # Miroir des filtres réels de sub_logistique (a_recevoir / a_livrer
            # / expedition_en_cours) — domaines de _get_logistique_payload.
            sub = scope.split(".", 1)[1]
            base_states = ["draft", "confirmed", "assigned", "partially_available", "waiting"]
            if sub == "a_recevoir":
                # v19.0.38.282.0 — pièces fournisseurs (purchase_id) RETIRÉES : la
                # réception des pièces achetées est passée au dashboard Magasin. La
                # logistique ne notifie plus que sur les MOTEURS clients (dossier_id).
                domain = [("picking_type_id.code", "=", "incoming"),
                          ("state", "in", base_states),
                          ("dossier_id", "!=", False)]
            elif sub == "a_livrer":
                domain = [("picking_type_id.code", "=", "outgoing"),
                          ("state", "in", ["draft", "confirmed", "waiting",
                                           "partially_available"])]
            elif sub == "expedition_en_cours":
                domain = [("picking_type_id.code", "=", "outgoing"),
                          ("state", "=", "assigned")]
            else:
                return []
            return [{"model": "stock.picking", "domain": domain, "fields": ("state",)}]
        if scope.startswith("direction_production."):
            # v19.0.33.0.153 — Dir prod ne notifie QUE sur ce qui réclame son
            # intervention propre. Tout le reste (démontage / magasin / usinage
            # / assemblage) est de la notification miroir parasite — l'info est
            # déjà chez l'acteur concerné.
            # v19.0.38.173.0 — aligné sur get_dossiers_to_plan() : source unique
            # = activité « À planifier » ouverte (créée au GO client pour les
            # flux diagnostic). Sous-scope « a_revoir » retiré.
            sub = scope.split(".", 1)[1]
            if sub == "a_planifier":
                # Recherche relationnelle (cf get_dossiers_to_plan) — pas le
                # champ calculé has_open_planification_activity en domaine.
                return [{
                    "model": "engine.dossier",
                    "domain": [
                        ("activity_ids.summary", "=like", "À planifier%"),
                        ("active", "=", True),
                        ("state", "not in",
                         ["livre", "archive", "refuse"]),
                    ],
                    "fields": ("state",),
                }]
            return []
        return []

    @api.model
    def _notification_demontage_domain(self, tab):
        # Augustin 2026-05-03 : domaine STRICTEMENT aligne sur la liste
        # affichee operateur (`_get_demontage_payload`). Sans cet alignement,
        # un WO `blocked` (DAG en attente) faisait remonter une pastille sans
        # qu'aucun WO ne soit visible dans le poste -> badge fantome.
        # v19.0.38.252.0 (Augustin — réalignement) : les filtres réels du
        # composant sont planifie / diag_en_cours / sablage_en_cours / a_livrer
        # (les anciens all/demo/sand ne matchaient plus rien → chips sans
        # pastille + mark-read fantôme). Domaines miroir du payload.
        # NB : _dashboard_operator_visible_wo_domain force state in
        # (ready/progress) → INUTILISABLE pour a_livrer (done). Chaque filtre
        # porte donc son state explicite ; date_start posée = planifié
        # individuellement (même règle que la liste opérateur).
        if tab == "diag_en_cours":
            wc_codes = ["demo"]
            extra = [("state", "=", "progress"), ("date_start", "!=", False)]
        elif tab == "sablage_en_cours":
            wc_codes = ["sand"]
            extra = [("state", "=", "progress"), ("date_start", "!=", False)]
        elif tab == "a_livrer":
            wc_codes = ["demo", "sand"]
            extra = [("state", "=", "done"),
                     ("refurbish_order_id.dossier_id.state", "in",
                      ["cq_valorisation", "attente_client"])]
        elif tab == "planifie":
            wc_codes = ["demo", "sand"]
            extra = [("state", "=", "ready"), ("date_start", "!=", False),
                     ("refurbish_order_id.state", "in",
                      ["confirmed", "in_progress"])]
        else:
            # Alias rétro-compat (all/demo/sand stockés en localStorage).
            wc_codes = {"demo": ["demo"], "sand": ["sand"]}.get(tab, ["demo", "sand"])
            extra = [("state", "in", self._dashboard_operator_wo_states()),
                     ("date_start", "!=", False)]
        wc_ids = self._resolve_workcenter_ids(wc_codes)
        domain = (
            ["|", ("refurbish_order_id.lot_id", "!=", False),
             ("refurbish_order_id.workflow_type", "=", "magasin_batch")]
            + self._dashboard_active_mo_domain()
            + extra
        )
        if wc_ids:
            domain.append(("workcenter_id", "in", wc_ids))
        return domain

    # ----------------------------------------------------------------
    # Sous-dashboard Commercial (= dashboard atelier existant renomme)
    # ----------------------------------------------------------------
    @api.model
    def _get_commercial_payload(self, filters):
        """Delegue au dashboard existant + remplace KPIs si tab='es'."""
        tab = filters.get("tab", "general")
        payload = self.get_dashboard_data(tab=tab, filters=filters)
        if tab == "es":
            payload["kpis"] = {
                "moteurs_assemblables": self._count_moteurs_assemblables(),
                "modeles_attente_pieces": self._count_modeles_attente_pieces(),
                "stock_dispo_total": self._sum_stock_dispo_es(),
                "backorders_count": self._count_backorders_es(),
            }
        # Sprint 14.24 Lot 2.1 — section Vendeurs sur l'onglet general
        if tab == "general":
            payload["vendors"] = self._get_commercial_vendors_data()
        # Annotation pastilles element-level (Augustin 2026-05-03)
        if payload.get("recent_dossiers"):
            self._annotate_unread(payload["recent_dossiers"], "engine.dossier")
        return payload

    @api.model
    def _count_moteurs_assemblables(self):
        """Nombre total de moteurs ES assemblables maintenant (somme units)."""
        engines = self.env["product.template"].search([
            ("is_engine_recondit", "=", True),
            ("active", "=", True),
        ])
        return sum(int(t.constructible_units or 0) for t in engines)

    @api.model
    def _count_modeles_attente_pieces(self):
        """Nombre de series moteur ES non assemblables (en attente pieces)."""
        engines = self.env["product.template"].search([
            ("is_engine_recondit", "=", True),
            ("active", "=", True),
        ])
        return sum(1 for t in engines if not t.is_constructible)

    @api.model
    def _sum_stock_dispo_es(self):
        """Somme qty_available sur le pool magasin "rectifiees / dispo"
        (etageres avec engine_repair_state_target='repaired' OU
        subassembly_type sans target_state).

        Sprint 14.85 : remplace l'ancien champ unique
        `engine_location_warehouse_ready_id` (drop) par le pool dynamique
        via helper `res.company._engine_qty_repaired_for_product`.
        """
        company = self.env.company
        engines = self.env["product.template"].search([
            ("is_engine_recondit", "=", True),
            ("active", "=", True),
        ])
        total = 0.0
        for tmpl in engines:
            variant = tmpl.product_variant_id
            if not variant:
                continue
            if company.engine_location_repaired_ids:
                total += company._engine_qty_repaired_for_product(variant)
            else:
                total += variant.qty_available
        return int(total)

    @api.model
    def _count_backorders_es(self):
        """Nombre de pickings backorder sur dossiers ES (placeholder simple)."""
        return self.env["stock.picking"].search_count([
            ("backorder_id", "!=", False),
            ("state", "in", ["assigned", "confirmed", "waiting"]),
        ])

    # ----------------------------------------------------------------
    # Sous-dashboard Atelier (techniciens + chef d'atelier)
    # ----------------------------------------------------------------
    @api.model
    def _get_atelier_payload(self, filters):
        """Atelier : Mon poste + Vue d'ensemble + Postes de travail + Planning + KPIs."""
        from datetime import timedelta
        Workorder = self.env["engine.refurbish.operation"]
        Production = self.env["engine.refurbish.order"]
        Workcenter = self.env["engine.workcenter"]

        # ----- Mon poste -----
        mon_poste = Workorder.search_read(
            [("user_id", "=", self.env.uid), ("state", "in", ["ready", "progress"])]
            + self._dashboard_active_mo_domain(),
            ["id", "name", "state", "workcenter_id", "refurbish_order_id", "date_start"],
            limit=20,
        )

        # ----- Vue d'ensemble : MO atelier en cours (Single OF) -----
        # Single OF acquis : 1 MO unique par dossier traverse tous les
        # statuts (RCPT → DIAG → WAIT → ACRD → ... → CQF).
        # - "OF a planifier" = MO state=draft (juste creees, attendent
        #   l'arbitrage du responsable production : date + operateur +
        #   priorite via wizard engine.production.schedule.wizard).
        # - "En diagnostic" = MO confirmees/en cours avec statut
        #   RCPT/DIAG/WAIT/DIAG_P (planifiees mais demontage pas demarre
        #   ou en cours).
        # - "En reconditionnement" = MO post-accord client (ACRD/SABL/
        #   QUALV/RECT/AEUS/USNE/MONT/CQ).
        to_plan_records = Production.search([
            ("lot_id", "!=", False),
            ("state", "=", "draft"),
        ], limit=30, order="create_date desc")
        all_active = Production.search([
            ("lot_id", "!=", False),
            ("state", "in", ["confirmed", "in_progress"]),
        ], limit=60)
        # v3.11.17 (2026-05-09) : drop code_statut_metier (champ supprimé).
        # Utilise dossier.state pour identifier les MO en phase Pré-OF.
        DIAG_STATES = {
            "reception_faite", "demontage_planifie", "demontage",
            "controle_valorisation", "cq_demontage", "attente_client",
        }

        def _dossier_state(prod):
            return prod.dossier_id.state if prod.dossier_id else False

        pre_of_records = all_active.filtered(
            lambda p: _dossier_state(p) in DIAG_STATES
        )[:30]
        of_records = all_active.filtered(
            lambda p: _dossier_state(p)
            and _dossier_state(p) not in DIAG_STATES
        )[:30]

        def _serialize_production(prod):
            """Enrichit avec emplacement moteur + statut planning + raison."""
            scheduling = getattr(prod, "scheduling_state", "to_plan") if "scheduling_state" in prod._fields else "to_plan"
            motor = prod.lot_id if hasattr(prod, "lot_id") and prod.lot_id else None
            location_name = ""
            # v3.11.17 (2026-05-09) : remplace motor.statut_metier_id.name par
            # le label du Selection dossier.state.
            if motor and motor.dossier_ids:
                dossier = motor.dossier_ids[:1]
                location_name = dict(
                    dossier._fields["state"]._description_selection(self.env)
                ).get(dossier.state, "")
            # v19.0.38.159.0 (Inc 3a drop chariots) — repli « emplacement du chariot
            # porteur » SUPPRIMÉ : l'OF refurbish n'a plus de package_id (chariot).
            # Sans dossier sur le moteur, on laisse l'emplacement vide.

            reason = ""
            if scheduling == "to_plan":
                if not prod.bom_id:
                    reason = "BOM non assignee"
                elif not prod.operation_ids:
                    reason = "Aucun workorder genere"
                else:
                    reason = "En attente de planification chef d'atelier"
            elif scheduling == "planned" and not prod.date_start:
                reason = "Date de demarrage manquante"

            return {
                "id": prod.id,
                "name": prod.name,
                "state": prod.state,
                "scheduling_state": scheduling,
                "unified_status_label": prod.unified_status_label or "",
                "unified_status_color": prod.unified_status_color or "muted",
                "product_id": [prod.refurbished_product_id.id, prod.refurbished_product_id.display_name] if prod.refurbished_product_id else False,
                "dossier_id": [prod.dossier_id.id, prod.dossier_id.ref or prod.dossier_id.name] if prod.dossier_id else False,
                "motor_barcode": motor.name if motor else "",
                "location_name": location_name,
                "reason_not_planned": reason,
                "date_start": str(prod.date_start) if prod.date_start else "",
                "wo_count": len(prod.operation_ids),
            }

        # ----- Postes de travail : charge par workcenter -----
        workcenters = Workcenter.search([("active", "=", True)], order="sequence, name")
        workcenter_load = []
        for wc in workcenters:
            wos_ready = Workorder.search([
                ("workcenter_id", "=", wc.id),
                ("state", "=", "ready"),
            ] + self._dashboard_active_mo_domain())
            wos_progress = Workorder.search([
                ("workcenter_id", "=", wc.id),
                ("state", "=", "progress"),
            ] + self._dashboard_active_mo_domain())
            # v19.0.38.208.0 — engine.refurbish.operation n'a PAS de champ
            # `duration_expected` (seulement `duration`, parti au drop mrp). Lire
            # `duration_expected` ici crashait (_get_atelier_payload, dead code mais
            # landmine si réactivé). Corrigé sur le champ réel.
            total_duration = sum(wos_ready.mapped("duration") or [0]) + sum(wos_progress.mapped("duration") or [0])
            queue_size = len(wos_ready) + len(wos_progress)
            charge_color = "green" if queue_size <= 2 else "orange" if queue_size <= 5 else "red"

            workorders_list = []
            for wo in (wos_progress + wos_ready)[:10]:
                workorders_list.append({
                    "id": wo.id,
                    "name": wo.name,
                    "state": wo.state,
                    "production_name": wo.refurbish_order_id.name if wo.refurbish_order_id else "",
                    "user_name": wo.user_id.name if wo.user_id else "",
                    "duration_expected": wo.duration or 0,
                    "duration": wo.duration or 0,
                    "date_start": str(wo.date_start) if wo.date_start else "",
                })

            workcenter_load.append({
                "id": wc.id,
                "name": wc.name,
                "code": wc.code or "",
                "queue_size": queue_size,
                "in_progress_count": len(wos_progress),
                "ready_count": len(wos_ready),
                "total_duration_min": int(total_duration),
                "total_duration_h": round(total_duration / 60, 1),
                "charge_color": charge_color,
                "workorders": workorders_list,
            })

        # ----- Planning : 7 jours x workcenters -----
        today = fields.Date.context_today(self)
        days = [today + timedelta(days=i) for i in range(7)]
        planning_grid = []
        for wc in workcenters:
            day_cells = []
            for d in days:
                wos = Workorder.search_read([
                    ("workcenter_id", "=", wc.id),
                    ("date_start", ">=", str(d) + " 00:00:00"),
                    ("date_start", "<=", str(d) + " 23:59:59"),
                    ("state", "in", ["ready", "progress"]),
                ] + self._dashboard_active_mo_domain(), ["id", "name", "state", "refurbish_order_id", "user_id", "duration"], limit=20)
                day_cells.append({
                    "date": str(d),
                    "wos": wos,
                    "wo_count": len(wos),
                })
            planning_grid.append({
                "workcenter_id": wc.id,
                "workcenter_name": wc.name,
                "workcenter_code": wc.code or "",
                "days": day_cells,
            })

        # ----- KPIs globaux -----
        from_dt = fields.Datetime.now() - timedelta(days=7)
        kpis = {
            "wo_termines_semaine": Workorder.search_count([
                ("state", "=", "done"),
                ("date_finished", ">=", from_dt),
            ]),
            "wo_en_retard": Workorder.search_count([
                ("state", "in", ["ready", "progress"]),
                # Augustin 2026-05-03 : seuil parametrable (cf company)
                ("date_start", "<", fields.Datetime.now() - timedelta(
                    hours=self.env.company.engine_dashboard_blocked_alert_hours or 24
                )),
            ] + self._dashboard_active_mo_domain()),
            "wo_en_cours": Workorder.search_count([("state", "=", "progress")] + self._dashboard_active_mo_domain()),
            "wo_a_planifier": Production.search_count([
                ("scheduling_state", "=", "to_plan"),
                ("state", "in", ["confirmed", "in_progress"]),
            ]) if "scheduling_state" in Production._fields else 0,
        }

        return {
            "mon_poste": mon_poste,
            "vue_ensemble": {
                "to_plan": [_serialize_production(p) for p in to_plan_records],
                "pre_of": [_serialize_production(p) for p in pre_of_records],
                "of": [_serialize_production(p) for p in of_records],
                "planning": Workorder.search_read(
                    [("state", "in", ["ready", "progress"]), ("date_start", "!=", False)]
                    + self._dashboard_active_mo_domain(),
                    ["id", "name", "workcenter_id", "date_start", "refurbish_order_id", "user_id"],
                    limit=50,
                ),
            },
            "workcenter_load": workcenter_load,
            "planning_grid": {
                "days": [{"date": str(d), "label": d.strftime("%a %d/%m")} for d in days],
                "workcenters": planning_grid,
            },
            "kpis": kpis,
        }

    # ----------------------------------------------------------------
    # Sous-dashboard Magasin (chef d'orchestre)
    # ----------------------------------------------------------------
    # v19.0.38.158.0 (Lot 2 drop chariots) — _get_chariots_in_rectif_ids
    # SUPPRIMÉ : il classait les chariots (stock.package) par preparation_state /
    # quants en Zone Rectif pour la colonne « En rectification » du Kanban
    # chariots, lui-même retiré. Plus de chariots logiciels.
    @api.model
    def _get_magasin_payload(self, filters):
        """Dashboard MAGASINIER (Inc 5, refonte 2026-06-09) — worklists par owner /
        emplacement / OF, SANS chariot logiciel (réservation par owner natif).

        Cadrage Augustin (2026-06-09) : le magasinier NE réceptionne PAS (la
        réception moteurs + pièces est 100 % Logistique). Son métier =
          - « À ranger » : ranger sur les étagères les pièces que la logistique
            a réceptionnées et déposées en zone de contrôle (putaway) ;
          - « Mon stock » : voir ce qu'il a physiquement au magasin (la réponse
            directe à « qu'est-ce que j'ai chez moi ») ;
          - « Transferts à valider » : les transferts internes en attente (appro
            zone créé dès le besoin, réception sablage, rangement, rebut, ES) ;
          - « Achats » : RFQ / bons de commande fournisseurs (vue native).

        Onglets : transferts_entrants / transferts_sortants / mon_stock / achats.
        Le filtre `tab` n'hydrate que la section affichée ; les compteurs de
        chips sont calculés à chaque payload (search_count peu coûteux) pour que
        les badges restent justes quel que soit l'onglet.
        v19.0.38.273.3 (Augustin) — onglet « À ranger » SUPPRIMÉ : le rangement
        étagère passe désormais par le transfert standard (Transferts entrants),
        avec putaway natif (règles admin) pour le stock CHKEN. Plus de putaway custom.
        """
        Quant = self.env["stock.quant"]
        Purchase = self.env["purchase.order"]

        f = filters or {}
        tab = f.get("tab", "mon_stock")

        company = self.env.company
        magasin = company.engine_location_magasin_id

        # v19.0.38.207.0 (Augustin) — « Mon stock » = TOUT le stock interne CHKEN
        # (où qu'il soit), pas seulement les étagères Magasin : le compteur suit le
        # même domaine que la vue encastrée (source unique _magasin_mon_stock_domain).
        mon_stock_count = Quant.search_count(self._magasin_mon_stock_domain())
        # v19.0.38.224.0 (Augustin — UN SEUL geste) — matérialise DIRECTEMENT les
        # transferts d'appro magasin→zone dont le besoin est RÉEL (pièces au magasin,
        # zone non encore approvisionnée) → ils apparaissent dans « Transferts à
        # valider » sans bouton « Fournir la zone » intermédiaire. Idempotent (ne
        # recrée pas si un transfert ouvert dest=zone existe déjà).
        self._engine_ensure_magasin_zone_supplies()
        # v19.0.38.226.0 (Augustin) — transferts SÉPARÉS entrant / sortant (plus
        # simple à comprendre pour le magasinier) : entrants = ce qui ARRIVE au
        # magasin (réception sablage, rangement, ES) ; sortants = ce qui SORT vers
        # l'atelier (fourniture zone) ou le rebut. Calculé une fois, réparti par
        # direction (sert les 2 chips ET les 2 onglets).
        all_transferts = self._get_magasin_transferts_a_valider_cards()
        transferts_entrants = [
            c for c in all_transferts if c["direction"] == "entrant"
        ]
        transferts_sortants = [
            c for c in all_transferts if c["direction"] == "sortant"
        ]
        # v19.0.38.282.0 (Augustin 2026-06-10) — RÉCEPTION FOURNISSEURS rapatriée du
        # dashboard Logistique vers le MAGASIN : le réceptionnaire ne s'occupe que
        # des moteurs clients ; les pièces ACHETÉES (pickings incoming liés à un
        # purchase) sont réceptionnées par le MAGASIN. Onglet dédié.
        reception_fournisseurs = self._get_magasin_reception_fournisseurs_cards()
        kpis = {
            # v19.0.38.273.3 — scope company (R4 multi-company) : sans filtre, le
            # compteur fuyait les RFQ de Flat Experts SAS dans le dashboard CHKEN.
            "rfq_a_valider": Purchase.search_count(
                [("state", "=", "draft"), ("company_id", "=", company.id)]),
            "mon_stock": mon_stock_count,
            "reception_fournisseurs": len(reception_fournisseurs),
            "transferts_entrants": len(transferts_entrants),
            "transferts_sortants": len(transferts_sortants),
        }

        payload = {"kpis": kpis, "tab": tab}

        # ---- Onglet « Réception fournisseurs » (pièces achetées) ----
        if tab == "reception_fournisseurs":
            payload["reception_fournisseurs"] = reception_fournisseurs

        # ---- Onglet « Mon stock » (tout le stock interne CHKEN) ----
        # v19.0.38.202.0 (Augustin) — le tableau custom (1 ligne/quant) devenait
        # interminable (>100 lignes, pas de recherche/regroupement) ET tombait en
        # texte foncé sur fond foncé en dark mode (table sans fond propre, contrairement
        # aux cartes .grev-wo-row blanches). On encastre la VUE NATIVE stock.quant
        # (comme l'onglet Achats) : recherche + filtres + regroupements Odoo complets,
        # chrome natif adaptatif au thème.
        # v19.0.38.207.0 (Augustin) — périmètre ÉLARGI : tout le stock interne CHKEN
        # (Magasin + Atelier + Zone Fabrication + zone de contrôle), groupé par
        # DÉTENTEUR, pas seulement les étagères Magasin (cf _magasin_mon_stock_domain).
        if tab == "mon_stock":
            payload["mon_stock_embed"] = self._get_magasin_mon_stock_embed()

        # ---- Onglet « Transferts entrants » (pièces qui arrivent au magasin) ----
        elif tab == "transferts_entrants":
            payload["transferts_entrants"] = transferts_entrants

        # ---- Onglet « Transferts sortants » (pièces qui sortent vers l'atelier) ----
        elif tab == "transferts_sortants":
            payload["transferts_sortants"] = transferts_sortants

        # ---- Onglet « Achats » ----
        # v19.0.38.252.0 (Augustin) — worklist OWL RETIRÉE (elle doublonnait le
        # dashboard natif purchase encastré, qui fait tout : bannière KPI, liste,
        # activités). On ne calcule plus achats_worklist (le backend ne calcule
        # pas l'invisible). L'onglet n'a plus de payload propre : la vue native
        # se charge côté client (rfqViewProps).

        return payload

    @api.model
    def _magasin_mon_stock_domain(self):
        """Domaine « Mon stock » — v19.0.38.207.0 (Augustin) : TOUT le stock interne
        CHKEN, où qu'il soit (Magasin/étagères + Atelier + Zone Fabrication + zone de
        contrôle…), PAS seulement les étagères Magasin. But : voir OÙ sont les pièces
        de chaque détenteur, y compris en cours de cycle (owner = client).

        `usage = 'internal'` exclut nativement le Rebut/Scrap (usage 'inventory'),
        le Transit, la Production (virtuel) et les emplacements 'view' (ex. racine
        Magasin) qui ne portent pas de quant. Scopé société CHKEN (R4).
        """
        return [
            ("company_id", "=", self.env.company.id),
            ("location_id.usage", "=", "internal"),
            ("quantity", ">", 0),
        ]

    @api.model
    def _get_magasin_mon_stock_embed(self):
        """« Mon stock » — config de la VUE NATIVE stock.quant encastrée.

        On ne renvoie pas de lignes : la vue native (list read-only + recherche)
        gère affichage, recherche, filtres et regroupements (Détenteur / Emplacement
        / Produit / Lot). Côté JS, regroupement par DÉTENTEUR par défaut → le stock
        entreprise (owner CHECK ENGINE / sans propriétaire) et les pièces de chaque
        client en cycle (owner = client) tombent dans des groupes distincts.

        Domaine = _magasin_mon_stock_domain (source unique, partagée avec le compteur
        de chip). On fournit les ids des 2 vues natives (la liste par défaut de
        stock.quant est l'éditable « inventaire » ; on force la liste SIMPLE read-only).
        """
        return {
            "domain": self._magasin_mon_stock_domain(),
            "list_view_id": self.env.ref("stock.view_stock_quant_tree_simple").id,
            "search_view_id": self.env.ref("stock.quant_search_view").id,
        }

    def _engine_ensure_magasin_zone_supplies(self):
        """v19.0.38.224.0 (Augustin — un seul geste) — pour chaque op rectif/assembly
        non démarrée d'un OF actif, s'assure qu'un transfert d'approvisionnement
        magasin→zone existe DÈS que le besoin est réel (pièces au magasin, zone non
        approvisionnée). Délègue l'idempotence + la non-anticipation à
        engine.refurbish.operation._engine_ensure_zone_supply (no-op si rien à
        fournir / transfert déjà ouvert). Chokepoint unique : à chaque ouverture du
        dashboard magasin, les besoins réels deviennent des « Transferts à valider »."""
        ops = self.env["engine.refurbish.operation"].search([
            ("operation_type", "in", ["rectif", "assembly"]),
            ("state", "in", ["pending", "ready"]),
            ("refurbish_order_id.state", "in", ["confirmed", "in_progress"]),
        ])
        if ops:
            ops._engine_ensure_zone_supply()

    def _get_magasin_fournir_zone_cards(self):
        """v19.0.38.195.0 (Inc M) — LE VERROU côté magasinier : opérations (rectif/
        assembly) en attente de fourniture = leur zone de poste est VIDE pour le
        propriétaire. 1 carte/op avec action « Fournir la zone » (déplace les pièces
        du magasin vers la zone, débloque l'opération). C'est la worklist actionnable
        qui rend le verrou pilotable au dashboard (sans scan)."""
        Op = self.env["engine.refurbish.operation"]
        Quant = self.env["stock.quant"]
        ops = Op.search([
            ("operation_type", "in", ["rectif", "assembly"]),
            ("state", "in", ["pending", "ready"]),
            ("refurbish_order_id.state", "in", ["confirmed", "in_progress"]),
        ])
        cards = []
        for op in ops:
            order = op.refurbish_order_id
            zone = op._engine_zone()
            if not zone:
                continue
            owner = order.owner_id
            dom = [("location_id", "child_of", zone.id), ("quantity", ">", 0)]
            if owner:
                dom.append(("owner_id", "=", owner.id))
            if Quant.search_count(dom):
                continue  # zone déjà approvisionnée → hors worklist
            dossier = order.dossier_id
            cards.append({
                "op_id": op.id,
                "op_name": op.name,
                "of_name": order.name,
                "dossier_ref": dossier.name if dossier else "",
                "zone_name": zone.display_name,
                "owner_name": owner.display_name if owner else "",
                "operation_type": op.operation_type,
            })
        return cards

    def _get_magasin_reception_fournisseurs_cards(self):
        """v19.0.38.282.0 (Augustin 2026-06-10) — RÉCEPTIONS DE PIÈCES ACHETÉES à
        traiter par le MAGASIN : pickings entrants (code='incoming') liés à une
        commande d'achat (`purchase_id`), non encore reçus. Rapatrié du dashboard
        Logistique (le réceptionnaire ne gère que les moteurs clients ; le magasin
        gère les pièces fournisseurs). Scopé company (R4). Le magasinier ouvre le
        picking, contrôle/scanne les quantités, valide (flux Odoo natif)."""
        company = self.env.company
        pickings = self.env["stock.picking"].search([
            ("picking_type_id.code", "=", "incoming"),
            ("purchase_id", "!=", False),
            ("state", "in",
             ["draft", "confirmed", "assigned", "partially_available", "waiting"]),
            ("company_id", "=", company.id),
        ], order="scheduled_date asc, id", limit=50)
        cards = []
        for pk in pickings:
            cards.append({
                "picking_id": pk.id,
                "picking_name": pk.name,
                "partner_name": pk.partner_id.name if pk.partner_id else "",
                "purchase_name": pk.purchase_id.name if pk.purchase_id else "",
                "scheduled_date": (
                    fields.Datetime.to_string(pk.scheduled_date)
                    if pk.scheduled_date else ""),
                "dest_name": pk.location_dest_id.display_name,
                "n_lines": len(pk.move_ids),
                "state": pk.state,
            })
        return cards

    def _get_magasin_transferts_a_valider_cards(self):
        """v19.0.38.214.0 (B4 — le magasin valide) / v19.0.38.226.0 (Augustin —
        entrant/sortant) — TOUS les transferts internes EN ATTENTE qu'un magasinier
        doit traiter (il ouvre le picking, saisit/scanne les quantités, valide).
        Chaque carte porte une `direction` pour les séparer dans le dashboard :
          - « entrant » (pièces qui ARRIVENT au magasin) : réception après sablage
            (Sablage→CHARIOTS), rangement étagère, rangement moteur reconditionné,
            ES non-sablable (Valo→Magasin) ;
          - « sortant » (pièces qui SORTENT du magasin) : fourniture d'une zone de
            l'atelier (Magasin→Rectif/Fab), mise au rebut.
        cf [[feedback_logiciel_ne_devance_pas_humain]]."""
        company = self.env.company
        # v19.0.38.250.0 — OR sur les moves liés à un OF : les pickings de la FAB
        # MAGASIN (magasin_batch, SANS dossier client — ex. rangement d'un
        # sous-ensemble produit) doivent aussi apparaître au magasinier.
        # v19.0.38.252.0 — + transferts MANUELS du magasinier (ni dossier ni OF).
        pickings = self.env["stock.picking"].search([
            ("picking_type_id.code", "=", "internal"),
            ("state", "in", ["assigned", "confirmed"]),
            "|", "|",
            ("dossier_id", "!=", False),
            ("move_ids.engine_refurbish_order_id", "!=", False),
            ("engine_is_magasin_manual", "=", True),
            ("company_id", "=", company.id),
        ], order="scheduled_date, id")
        magasin = company.engine_location_magasin_id
        chariots = company._get_engine_magasin_chariot_location()
        recond = company._get_engine_reconditioned_location() \
            if hasattr(company, "_get_engine_reconditioned_location") else False
        rebut = company._get_engine_rebut_location() \
            if hasattr(company, "_get_engine_rebut_location") else False

        def _kind_label(dest):
            """Libellé court de l'action attendue, déduit de la destination."""
            path = dest.parent_path or ""
            if chariots and (dest.id == chariots.id or path.startswith(
                    chariots.parent_path or "§")):
                return ("recevoir", _("Réceptionner au magasin"))
            if magasin and (dest.id == magasin.id or path.startswith(
                    magasin.parent_path or "§")):
                return ("ranger", _("Ranger sur l'étagère"))
            if recond and dest.id == recond.id:
                return ("ranger", _("Ranger (moteur reconditionné)"))
            if rebut and dest.id == rebut.id:
                return ("rebut", _("Mettre au rebut"))
            return ("fournir", _("Fournir la zone « %s »") % dest.display_name)

        # Sens du transfert vu du MAGASIN : ce qui arrive (entrant) vs ce qui sort
        # vers l'atelier / le rebut (sortant).
        direction_of = {
            "recevoir": "entrant", "ranger": "entrant",
            "fournir": "sortant", "rebut": "sortant",
        }
        cards = []
        for pk in pickings:
            dossier = pk.dossier_id
            kind, label = _kind_label(pk.location_dest_id)
            type_of = pk.type_OF or (dossier.type_OF if dossier else "")
            # v19.0.39.x — code flux (bordure gauche carte transfert). type_OF du
            # picking/dossier (lower) ; fallback workflow_type de l'OF porté par
            # un move (transferts FAB MAGASIN, sans dossier client → magasin_batch).
            flow_code = (type_of or "").lower()
            if not flow_code:
                mv_order = pk.move_ids.mapped("engine_refurbish_order_id")[:1]
                flow_code = mv_order.workflow_type if mv_order else ""
            cards.append({
                "picking_id": pk.id,
                "picking_name": pk.name,
                "dossier_ref": dossier.name if dossier else "",
                "type_OF": type_of,
                "flow": flow_code,
                "src_name": pk.location_id.display_name,
                "dest_name": pk.location_dest_id.display_name,
                "n_lines": len(pk.move_ids),
                "kind": kind,
                "direction": direction_of.get(kind, "sortant"),
                "action_label": label,
            })
        return cards

    # v19.0.38.252.0 (Augustin) — _get_magasin_achats_worklist SUPPRIMÉE : les
    # cartes OWL de l'onglet Achats (sans fournisseur / RFQ à valider / à
    # recevoir) doublonnaient le dashboard natif purchase encastré, qui fait
    # tout. Les pièces sans fournisseur restent visibles nativement (RFQ
    # « Fournisseur à définir »").

    @api.model
    def magasin_validate_transfer(self, picking_id):
        """v19.0.38.214.0 (B4) — RPC : le magasinier VALIDE un transfert interne en
        attente d'un clic (= il a fait le geste physique). C'est cette validation
        qui dépose réellement les pièces dans la zone destination et débloque
        l'aval (gate présence-en-zone)."""
        pk = self.env["stock.picking"].browse(picking_id)
        if not pk.exists():
            raise UserError(_("Transfert introuvable."))
        if pk.state in ("done", "cancel"):
            return {
                "type": "ir.actions.client", "tag": "display_notification",
                "params": {"type": "info", "title": _("Déjà traité"),
                           "message": _("Ce transfert est déjà %s.") % pk.state,
                           "sticky": False},
            }
        # v19.0.38.252.0 (Augustin) — transfert d'APPRO (kit rectif/fab) : le
        # restant non saisi part en RELIQUAT natif (backorder auto, sans wizard)
        # au lieu d'être annulé silencieusement. Les autres transferts magasin
        # (sablage→CHARIOTS, retours…) gardent le comportement « pas de
        # reliquat » (quantités exactes connues).
        ctx = dict(engine_inter_wo_system_action=True, skip_backorder=True)
        if not pk.engine_is_zone_supply:
            ctx["picking_ids_not_to_backorder"] = pk.ids
        pk.with_context(**ctx).button_validate()
        # Rafraîchit les états d'opération du dossier (gate présence-en-zone passe).
        if pk.dossier_id:
            pk.dossier_id.refurbish_order_ids.operation_ids\
                ._engine_refresh_ready_states()
        return {
            "type": "ir.actions.client", "tag": "display_notification",
            "params": {"type": "success", "title": _("Transfert validé"),
                       "message": _("« %s » validé — pièces déposées.") % pk.name,
                       "sticky": False},
        }

    @api.model
    def magasin_supply_zone(self, operation_id):
        """v19.0.38.195.0 (Inc M) — RPC « Fournir la zone » : le magasinier déplace
        les pièces du magasin vers la zone du poste de l'opération (débloque le
        verrou). Délègue à engine.refurbish.operation.action_magasin_supply_zone."""
        op = self.env["engine.refurbish.operation"].browse(operation_id)
        if not op.exists():
            return {
                "type": "ir.actions.client", "tag": "display_notification",
                "params": {"type": "danger", "title": _("Erreur"),
                           "message": _("Opération introuvable."), "sticky": False},
            }
        return op.action_magasin_supply_zone()

    @api.model
    def magasin_new_transfer(self, direction):
        """v19.0.38.227.0 (Augustin) — le magasinier crée LUI-MÊME un transfert
        interne quand il en a besoin (pas seulement ceux générés par les OF). On
        crée un picking interne brouillon avec le bout MAGASIN déjà figé, puis on
        l'ouvre en formulaire : il ajoute les produits/quantités, choisit l'autre
        bout, confirme et valide (flux Odoo natif). On pose les emplacements à la
        CRÉATION (valeur explicite > precompute) car `_compute_location_id` les
        écraserait sinon depuis le type d'opération (cf
        _odoo_reference/stock/models/stock_picking.py:991).

          - « entrant » : destination = Magasin (source à choisir) ;
          - « sortant » : source = Magasin (destination à choisir, ex. zone atelier).
        """
        company = self.env.company
        magasin = company.engine_location_magasin_id
        if not magasin:
            raise UserError(_("Aucun emplacement Magasin défini pour la société."))
        picking_type = self.env["stock.picking.type"].search([
            ("code", "=", "internal"),
            ("warehouse_id.company_id", "=", company.id),
        ], limit=1)
        if not picking_type:
            raise UserError(_("Aucun type d'opération interne configuré."))
        # Autre bout = défaut du type d'opération (emplacement interne valide), que
        # le magasinier ajuste dans le formulaire.
        default_src = picking_type.default_location_src_id
        default_dest = picking_type.default_location_dest_id
        if direction == "entrant":
            src = default_src or magasin
            dest = magasin
            name = _("Nouveau transfert entrant (vers le magasin)")
        else:
            src = magasin
            dest = default_dest or magasin
            name = _("Nouveau transfert sortant (depuis le magasin)")
        picking = self.env["stock.picking"].create({
            "picking_type_id": picking_type.id,
            "location_id": src.id,
            "location_dest_id": dest.id,
            "company_id": company.id,
            # v19.0.38.252.0 — marqueur : sans lui ce picking (ni dossier ni OF)
            # disparaissait de « Transferts à valider » en quittant le formulaire.
            "engine_is_magasin_manual": True,
        })
        return {
            "type": "ir.actions.act_window",
            "name": name,
            "res_model": "stock.picking",
            "res_id": picking.id,
            "view_mode": "form",
            "views": [[False, "form"]],
            "target": "current",
        }

    @api.model
    def _get_motor_es_cards(self):
        """Liste cards moteurs ES groupees par sous-categorie de "Moteurs".

        Sprint 14.88 (Augustin 2026-05-06) : refonte du regroupement.
        Avant, chaque product.template moteur était sa propre "série"
        (16+ chips dans le filtre, redondance : M96.01, M96.03, M97.01...).
        Désormais, on regroupe par sous-catégorie directe de la catégorie
        racine "Moteurs" : ME / M9 / MA / M4 / G9 (5 chips, alignées avec
        la nomenclature client). Chaque catégorie contient tous les variants
        moteurs (product.product) de TOUS les templates dont la categ_id
        est descendante de cette sous-catégorie.

        Format inchangé côté front : list of {id, name, variants:[card],
        signal, variant_count, constructible_units_total, ...}.
        """
        Tmpl = self.env["product.template"]
        Category = self.env["product.category"]
        if "is_engine_recondit" not in Tmpl._fields:
            return []

        # Sous-catégories directes de "Moteurs" (chips métier).
        root = self.env.ref(
            "octavize_check_engine.category_engine_motor",
            raise_if_not_found=False,
        )
        if not root:
            return []
        sub_categories = Category.search(
            [("parent_id", "=", root.id)],
            order="name asc",
        )

        priority_map = {"good": 0, "warning": 1, "danger": 2, "empty": 3}
        signal_priority = {"good": 3, "warning": 2, "danger": 1, "empty": 0}

        series = []
        for cat in sub_categories:
            # Tous les templates moteur recondit dont la categ_id est
            # descendante de cette sous-catégorie (child_of). Couvre les
            # cas futurs où on ajouterait un sous-sous-niveau (ex: M9.7).
            templates = Tmpl.search([
                ("is_engine_recondit", "=", True),
                ("active", "=", True),
                ("categ_id", "child_of", cat.id),
            ])
            variants = []
            for tmpl in templates:
                for variant in tmpl.product_variant_ids:
                    variant_card = self._build_motor_es_variant_card(variant, tmpl)
                    if variant_card:
                        variants.append(variant_card)
            if not variants:
                # On garde quand même la chip (count=0) pour que l'admin voie
                # une catégorie vide à remplir, ou on skip ? On skip pour
                # un dashboard épuré (seule les catégories peuplées comptent).
                continue
            variants.sort(key=lambda c: (priority_map.get(c["signal"], 9), c["name"]))
            best_signal = max(
                (v.get("signal", "empty") for v in variants),
                key=lambda s: signal_priority.get(s, 0),
            )
            series.append({
                "id": cat.id,  # categ_id (utilisé comme id chip côté front)
                "name": cat.name,
                "default_code": "",
                "family_id": cat.id,
                "family_name": cat.name,
                "variant_count": len(variants),
                "constructible_units_total": sum(v.get("constructible_units", 0) for v in variants),
                "variants": variants,
                "signal": best_signal,
            })
        # Tri stable par nom de catégorie.
        series.sort(key=lambda s: s["name"])
        return series

    @api.model
    def _build_motor_es_variant_card(self, variant, tmpl):
        """Card pour un variant moteur (product.product). Calcule le
        breakdown des pieces avec 4 status visuels :
          - neuf        : stock disponible >= besoin (dispo immediate)
          - rectifie    : lot repair_state='repaired' couvre le besoin
          - rectifiable : lot repair_state='to_repair' present (a rectifier)
          - a_commander : pas de stock, fournisseur configure (RFQ possible)
          - missing     : pas de stock, pas de fournisseur (catalogue incomplet)
        14.78 : si breakdown entierement vide (BOM moteur sans pieces ou
        absente), on renvoie quand meme une card avec signal 'empty' et
        verdict explicite, pour que l'utilisateur voie le moteur et sache
        qu'il doit completer la BOM. Avant, la card etait silencieusement
        skipee → KPI "modeles en attente" non aligne avec section construct.
        """
        breakdown = self._compute_motor_parts_breakdown_variant(variant)
        if not any(breakdown.values()):
            return {
                "id": variant.id,
                "tmpl_id": tmpl.id,
                "name": variant.display_name,
                "default_code": variant.default_code or "",
                "signal": "empty",
                "is_constructible": False,
                "constructible_units": 0,
                "verdict_label": _("BOM moteur vide — completer la nomenclature pour activer la constructibilite"),
                "verdict_signal": "info",
                "lines": [],
                "neuf": [], "rectifie": [], "rectifiable": [],
                "a_commander": [], "missing": [],
            }
        has_rectifiable = bool(breakdown["rectifiable"])
        has_a_commander = bool(breakdown["a_commander"])
        has_missing = bool(breakdown["missing"])
        # is_constructible : tous les pieces sont en stock neuf ou deja rectifie
        is_constructible = (
            not breakdown["rectifiable"]
            and not breakdown["a_commander"]
            and not breakdown["missing"]
            and (breakdown["neuf"] or breakdown["rectifie"])
        )
        # constructible_units : min ratio sur toutes les lignes en stock neuf
        # ou deja rectifie. Le bucket "neuf" couvre via qty_neuf_available,
        # le bucket "rectifie" via qty_rectifie_available -- on prend le bon
        # selon le bucket de provenance.
        if is_constructible:
            ratios = []
            for entry in breakdown["neuf"]:
                qty_avail = entry.get("qty_neuf_available", 0)
                qty_req = entry.get("qty_required", 1)
                if qty_req > 0:
                    ratios.append(int(qty_avail // qty_req))
            for entry in breakdown["rectifie"]:
                qty_avail = entry.get("qty_rectifie_available", 0)
                qty_req = entry.get("qty_required", 1)
                if qty_req > 0:
                    ratios.append(int(qty_avail // qty_req))
            constructible_units = min(ratios) if ratios else 0
        else:
            constructible_units = 0

        if is_constructible:
            signal = "good"
        elif has_rectifiable and not has_a_commander and not has_missing:
            signal = "warning"
        else:
            signal = "danger"

        # Augustin 2026-05-03 : verdict bandeau (1 phrase d'action). Resume
        # ce qu'il faut faire pour passer a +1 moteur assemblable.
        if is_constructible:
            verdict_label = _("Assemblable maintenant — %d unité(s) possible(s)") % (
                constructible_units or 1
            )
            verdict_signal = "good"
        else:
            actions = []
            if has_a_commander:
                actions.append(_("commander %d pièce(s)") % len(breakdown["a_commander"]))
            if has_missing:
                actions.append(_("créer %d fournisseur(s)") % len(breakdown["missing"]))
            if has_rectifiable:
                actions.append(_("rectifier %d pièce(s)") % len(breakdown["rectifiable"]))
            if actions:
                verdict_label = _("Pour 1 moteur de plus : %s") % " + ".join(actions)
            else:
                verdict_label = _("Pas de pièce listée dans la BOM")
            verdict_signal = "danger" if (has_a_commander or has_missing) else "warning"

        return {
            "id": variant.id,
            "tmpl_id": tmpl.id,
            "name": variant.display_name,
            "default_code": variant.default_code or "",
            "signal": signal,
            "is_constructible": is_constructible,
            "constructible_units": constructible_units,
            "parts_count_neuf": len(breakdown["neuf"]),
            "parts_count_rectifie": len(breakdown["rectifie"]),
            "parts_count_rectifiable": len(breakdown["rectifiable"]),
            "parts_count_a_commander": len(breakdown["a_commander"]),
            "parts_count_missing": len(breakdown["missing"]),
            "parts": breakdown,
            # Augustin 2026-05-03 : `lines` = liste plate par BOM pour la
            # nouvelle vue tableau inline. Chaque entree contient les 4
            # stocks + has_supplier + default_source.
            "lines": breakdown["lines"],
            "verdict_label": verdict_label,
            "verdict_signal": verdict_signal,
            "has_rectifiable": has_rectifiable,
            "has_a_commander": has_a_commander or has_missing,
            "can_launch_assembly":              is_constructible,
            "can_launch_rectif_assembly":       has_rectifiable and not has_a_commander and not has_missing,
            "can_launch_rfq_rectif_assembly":   has_a_commander or has_missing,
        }

    @api.model
    def _compute_motor_parts_breakdown_variant(self, variant):
        """Variant-based breakdown : 5 buckets (neuf / rectifie / rectifiable
        / a_commander / missing) + liste plate `lines` de toutes les pieces
        BOM avec leurs 2 stocks reels (Repaired/dispo + A rectifier).

        Sprint 14.81 (Augustin 2026-05-06) : refonte sur le pool magasin
        dynamique. L'admin configure les etagères magasin via les 2 tags
        sur stock.location (engine_subassembly_type +
        engine_repair_state_target) et le breakdown agrege via les
        computed Many2many de res.company :
          - engine_location_repaired_ids   -> stock "neuf" (= rectifie/dispo)
          - engine_location_to_repair_ids  -> stock "a rectifier"

        Decision archi 2026-05-06 : "les stocks neufs sont en fait les
        stocks deja rectifies", donc plus de notion Neuf separee. Le bucket
        "neuf" du contrat front correspond desormais aux pieces dispo
        montage (repaired ou kits achat fournisseur sans target_state).

        Sprint 14.90 (Augustin 2026-05-06) : la liste des composants doit
        couvrir TOUTES les pieces de la BOM assemblage (ex: LongBlock /
        ShortBlock). On utilise `_flatten_bom_phantom` qui agrege en
        cascade. v3.11.90 : drop ref `can_be_checked` (champ supprimé).
        """
        Bom = self.env["engine.bom"]
        result = {"neuf": [], "rectifie": [], "rectifiable": [],
                  "a_commander": [], "missing": [], "lines": []}
        if not variant:
            return result
        bom = Bom._bom_find(variant).get(variant)
        if not bom:
            return result

        # Sprint 14.90 : agrégation flat de tous les composants de la BOM
        # assemblage (cascade phantoms inclus). Retourne [{product, qty,
        # parent_kit}, ...] avec déjà la déduplication par product.
        flat_entries = self._flatten_bom_phantom(bom, qty=1.0)
        # Re-aggrege par product pour fusionner les éventuelles entrées
        # multiples du même produit (LB et SB n'apparaissent qu'une fois,
        # mais on protège en généralisant).
        # v19.0.33.0.144 (Augustin 2026-05-26) — préserve `parent_kit`
        # (nom du kit phantom direct) pour permettre le groupby/collapse
        # côté frontend (vue dépliable).
        # v19.0.33.0.147 (Augustin 2026-05-26) — agrégation par
        # (product_id, kit_path) au lieu de product_id seul. Sinon les
        # pièces présentes dans plusieurs kits (ex: vis dans Kit Culasse
        # Banc 1 ET Banc 2) sont collapsed sur le 1er kit trouvé, et
        # Banc 2 apparaît tronqué (4 pièces au lieu de 29).
        agg = {}
        for entry in flat_entries:
            product = entry["product"]
            qty = entry["qty"]
            if not product:
                continue
            path = tuple(entry.get("kit_path", []) or [])
            key = (product.id, path)
            if key not in agg:
                agg[key] = {
                    "product": product,
                    "qty_required": 0.0,
                    "parent_kit": entry.get("parent_kit", "") or "",
                    "kit_path": list(path),
                }
            agg[key]["qty_required"] += qty
        # Format compatible avec la boucle existante (objet line-like).
        lines = [
            type("BomLineLite", (), {
                "product_id": e["product"],
                "product_qty": e["qty_required"],
                "parent_kit": e["parent_kit"],
                "kit_path": e["kit_path"],
            })()
            for e in agg.values()
        ]

        company = self.env.company

        for line in lines:
            product = line.product_id
            if not product:
                continue
            qty_required = float(getattr(line, "product_qty", 1.0) or 1.0)

            # Sprint 19.0.31.0.10 : helpers res.company refactorés (lookup
            # récursif magasin + filtre lot.repair_state). Couvre 100 % des
            # pièces du BOM (plus seulement Bloc/Culasse/Vilo tagués).
            qty_available = company._engine_qty_repaired_for_product(product)
            qty_repaired = 0.0  # legacy compat key — fusionné dans qty_available
            qty_to_repair = company._engine_qty_to_repair_for_product(product)

            has_supplier = bool(product.seller_ids)

            # Sprint 14.92 (Augustin 2026-05-06) : 2 statuts effectifs
            # post-fusion neuf/rectifie. Priorite : rectifie (= pret fab)
            # > rectifier (= a rectifier avant fab) > commander > attente.
            if qty_available >= qty_required:
                default_source = "rectifie"
            elif (qty_available + qty_to_repair) >= qty_required:
                default_source = "rectifier"
            elif has_supplier:
                default_source = "commander"
            else:
                default_source = "attente"

            # Augustin 2026-05-03 (fix 13.56) : noms alignes sur le contrat
            # front (template OWL + JS _collectLineChoices + RPC
            # _magasin_open_rectif_from_choices). Avant : `qty_available`,
            # `qty_repaired`, `qty_to_repair` -> badges vides dans le tableau
            # inline (template lit `qty_neuf_available` etc.) et
            # `_magasin_open_rectif_from_choices` recevait des None.
            # v19.0.33.0.147 — id composite (product.id + kit_path) pour
            # éviter collision côté frontend quand une pièce existe dans
            # plusieurs kits (ex: vis dans Kit Culasse Banc 1 et Banc 2).
            kit_path_value = getattr(line, "kit_path", []) or []
            unique_id = "%s::%s" % (
                product.id,
                "/".join(kit_path_value),
            )
            entry = {
                "id": unique_id,
                "product_id": product.id,
                "name": product.display_name,
                "default_code": product.default_code or "",
                "qty_required": qty_required,
                "qty_neuf_available": qty_available,
                "qty_rectifie_available": qty_repaired,
                "qty_to_repair_available": qty_to_repair,
                "has_supplier": has_supplier,
                "default_source": default_source,
                # v19.0.33.0.144-145 (Augustin 2026-05-26) — kit phantom
                # parent + chaîne complète des kits parents pour outline
                # multi-niveau côté frontend.
                "kit_label": getattr(line, "parent_kit", "") or _("Pièces isolées"),
                "kit_path": kit_path_value,
            }

            # Attribution dans les 5 buckets historiques (compat pills)
            if qty_available >= qty_required:
                result["neuf"].append(entry)
            elif qty_repaired >= qty_required:
                entry["qty_missing"] = max(0, qty_required - qty_available)
                result["rectifie"].append(entry)
            elif (qty_available + qty_repaired + qty_to_repair) >= qty_required:
                entry["qty_missing"] = qty_required - qty_available - qty_repaired
                result["rectifiable"].append(entry)
            else:
                entry["qty_missing"] = qty_required - qty_available - qty_repaired - qty_to_repair
                if has_supplier:
                    result["a_commander"].append(entry)
                else:
                    result["missing"].append(entry)

            # Liste plate pour la nouvelle vue tableau
            result["lines"].append(entry)
        return result

    @api.model
    def _compute_motor_parts_breakdown(self, tmpl):
        """Pour un product.template moteur ES, calcule le breakdown des
        bom_lines (sous-ensembles + kits + accessoires) en 4 buckets :
          - available  : qty stock magasin >= qty_required
          - to_repair  : lots avec repair_state='to_repair' couvrent le besoin
          - to_order   : produit existe mais stock + lots insuffisant -> RFQ
          - missing    : produit absent du catalogue (rare)
        """
        Tmpl = self.env["product.template"]
        Bom = self.env["engine.bom"]
        Lot = self.env["stock.lot"]

        result = {"available": [], "to_repair": [], "to_order": [], "missing": []}
        variant = tmpl.product_variant_id
        if not variant:
            return result

        bom = Bom._bom_find(variant).get(variant)
        if not bom:
            return result

        try:
            lines = bom._get_exploded_bom_lines_for_checklist()
        except Exception:
            lines = bom.bom_line_ids

        company = self.env.company
        magasin_loc = getattr(company, "engine_location_magasin_id", False)
        # Sprint 14.85 : suppression du fallback engine_location_warehouse_ready_id
        # (champ droppe). Le pool repaired sert si magasin_loc absent.
        for line in lines:
            product = line.product_id
            qty_required = float(getattr(line, "product_qty", 1.0) or 1.0)
            if not product:
                continue
            # Dispo en stock magasin (qty available)
            if magasin_loc:
                qty_stock = product.with_context(location=magasin_loc.id).qty_available
            elif company.engine_location_repaired_ids:
                qty_stock = company._engine_qty_repaired_for_product(product)
            else:
                qty_stock = product.qty_available

            # Lots a rectifier dispo
            qty_to_repair = 0.0
            if "repair_state" in Lot._fields:
                lots_to_repair = Lot.search([
                    ("product_id", "=", product.id),
                    ("repair_state", "=", "to_repair"),
                ])
                qty_to_repair = sum(l.product_qty if hasattr(l, "product_qty") else 1.0
                                    for l in lots_to_repair)

            entry = {
                "id": product.id,
                "name": product.display_name,
                "default_code": product.default_code or "",
                "qty_required": qty_required,
                "qty_stock": qty_stock,
                "qty_to_repair": qty_to_repair,
            }

            if qty_stock >= qty_required:
                result["available"].append(entry)
            elif (qty_stock + qty_to_repair) >= qty_required:
                entry["qty_missing"] = qty_required - qty_stock
                result["to_repair"].append(entry)
            else:
                entry["qty_missing"] = qty_required - qty_stock - qty_to_repair
                # Distinction : si le produit a au moins 1 fournisseur configure
                # -> to_order (commande possible). Sinon -> missing (catalogue
                # incomplet).
                has_supplier = bool(product.seller_ids)
                if has_supplier:
                    result["to_order"].append(entry)
                else:
                    result["missing"].append(entry)
        return result

    @api.model
    def _get_magasin_alertes_top(self, limit=5):
        """Top alertes stock : produits magasin sous le seuil min."""
        Tmpl = self.env["product.template"]
        if "stock_min" not in Tmpl._fields:
            return []
        company = self.env.company
        magasin_loc = getattr(company, "engine_location_magasin_id", False)
        # Refonte 14.0 : stock_min/stock_max sont compute non stockes
        # (proxy vers stock.warehouse.orderpoint trigger=manual). Filtre
        # SQL impossible ("Cannot convert to SQL"). On cherche directement
        # les orderpoints natifs avec qty_min > 0 puis on remonte aux
        # templates engine recondit.
        Orderpoint = self.env["stock.warehouse.orderpoint"]
        active_orderpoints = Orderpoint.search([
            ("trigger", "=", "manual"),
            ("product_min_qty", ">", 0),
            ("active", "=", True),
        ], limit=200)
        engines = active_orderpoints.product_id.product_tmpl_id.filtered(
            lambda t: t.active and t.is_engine_recondit and t.type == "consu"
        )
        alerts = []
        for tmpl in engines:
            variant = tmpl.product_variant_id
            if not variant:
                continue
            ctx = {"location": magasin_loc.id} if magasin_loc else {}
            qty = variant.with_context(**ctx).qty_available if ctx else variant.qty_available
            stock_min = int(getattr(tmpl, "stock_min", 0) or 0)
            if qty < stock_min:
                alerts.append({
                    "id": tmpl.id,
                    "name": tmpl.name,
                    "default_code": tmpl.default_code or "",
                    "qty": int(qty),
                    "stock_min": stock_min,
                    "delta": int(stock_min - qty),
                })
        alerts.sort(key=lambda a: -a["delta"])
        return alerts[:limit]

    # ---- Seeder test environnement (Augustin 2026-05-03)
    @api.model
    def seed_test_stocks_for_magasin(self, variant_id=None):
        """Genere un environnement de test stocks varies pour qualifier le
        wizard de preparation assemblage : pour chaque pieces de la BOM du
        variant moteur, distribue pseudo-aleatoirement (basee sur product.id)
        l'une des 5 situations :
          - 0 mod 5 : full stock neuf (>= qty_required * 5)
          - 1 mod 5 : stock partiel + lots `repaired` (deja rectifie)
          - 2 mod 5 : pas de stock + lots `to_repair` (a rectifier)
          - 3 mod 5 : pas de stock, fournisseur configure (a commander)
          - 4 mod 5 : pas de stock, pas de fournisseur (manquant)

        Cree aussi quelques RFQ (purchase.order draft/sent) pour visualiser
        la file approvisionnement.

        Idempotent : skip si stock deja en place pour le produit.
        Renvoie un dict resume.
        """
        Product = self.env["product.product"]
        Tmpl = self.env["product.template"]
        Bom = self.env["engine.bom"]
        Lot = self.env["stock.lot"]
        Quant = self.env["stock.quant"]
        Purchase = self.env["purchase.order"]
        company = self.env.company

        if not variant_id:
            tmpl = Tmpl.search([("is_engine_recondit", "=", True)], limit=1)
            if not tmpl:
                return {"error": "Aucun product.template engine_recondit trouve."}
            variant = tmpl.product_variant_id
        else:
            variant = Product.browse(variant_id)
        if not variant:
            return {"error": "Variant introuvable."}

        bom = Bom._bom_find(variant, company_id=company.id).get(variant)
        if not bom:
            return {"error": "Aucune BOM pour ce variant."}
        try:
            lines = bom._get_exploded_bom_lines_for_checklist()
        except Exception:
            lines = bom.bom_line_ids

        # Sprint 14.81 (Augustin 2026-05-06) : pool magasin dynamique. On
        # prend la premiere etagère taguee de chaque categorie pour le seed.
        # Plus de notion "Neuf" separee : seed neuf et rectifie sur la meme
        # premiere etagère "repaired" (representative du pool dispo montage).
        loc_neuf = company.engine_location_repaired_ids[:1]
        loc_recond = company.engine_location_repaired_ids[:1]
        loc_to_repair = company.engine_location_to_repair_ids[:1]
        if not (loc_neuf and loc_to_repair):
            return {
                "error": (
                    "Pool magasin non configure : aucune etagère taguee "
                    "engine_repair_state_target='repaired' / 'to_repair' "
                    "trouvee sous engine_location_magasin_id. Configurer "
                    "via Inventory > Configuration > Locations."
                )
            }

        summary = {"neuf": 0, "rectifie": 0, "to_repair": 0, "to_order": 0, "missing": 0}
        rfq_products_by_supplier = {}
        seen_products = set()

        for line in lines:
            product = line.product_id
            if not product or product.id in seen_products:
                continue
            seen_products.add(product.id)
            qty_required = float(getattr(line, "product_qty", 1.0) or 1.0)
            bucket = product.id % 5

            # Verifie qu'il n'y a pas deja du stock genere par ce seeder
            # dans l'une des 3 sous-locations
            existing_qty = Quant.search_count([
                ("product_id", "=", product.id),
                ("location_id", "in", [loc_neuf.id, loc_recond.id, loc_to_repair.id]),
                ("quantity", ">", 0),
            ])
            already_seeded = existing_qty > 0

            if bucket == 0:
                # Stock neuf full -> Magasin Neuf
                if not already_seeded:
                    Quant.with_context(inventory_mode=True).create({
                        "product_id": product.id,
                        "location_id": loc_neuf.id,
                        "quantity": qty_required * 5,
                    })
                summary["neuf"] += 1
            elif bucket == 1:
                # Pieces deja rectifiees -> Magasin Reconditionne
                # (qty couverte avec une marge)
                if not already_seeded:
                    Quant.with_context(inventory_mode=True).create({
                        "product_id": product.id,
                        "location_id": loc_recond.id,
                        "quantity": qty_required + 1,
                    })
                summary["rectifie"] += 1
            elif bucket == 2:
                # Pieces a rectifier -> Magasin A rectifier
                if not already_seeded:
                    Quant.with_context(inventory_mode=True).create({
                        "product_id": product.id,
                        "location_id": loc_to_repair.id,
                        "quantity": qty_required + 1,
                    })
                summary["to_repair"] += 1
            elif bucket == 3:
                # Pas de stock, fournisseur configure -> a commander
                # On groupe pour creer les RFQ apres
                supplier = product.seller_ids[:1]
                if not supplier:
                    # Cree un fournisseur generique de test
                    partner = self.env["res.partner"].search([
                        ("name", "=", "Fournisseur Test (auto-seeded)"),
                    ], limit=1)
                    if not partner:
                        partner = self.env["res.partner"].create({
                            "name": "Fournisseur Test (auto-seeded)",
                            "supplier_rank": 1,
                        })
                    self.env["product.supplierinfo"].create({
                        "partner_id": partner.id,
                        "product_tmpl_id": product.product_tmpl_id.id,
                        "min_qty": 1,
                        "price": 10.0,
                    })
                    rfq_products_by_supplier.setdefault(partner.id, []).append(
                        (product, qty_required)
                    )
                else:
                    rfq_products_by_supplier.setdefault(supplier.partner_id.id, []).append(
                        (product, qty_required)
                    )
                summary["to_order"] += 1
            else:  # bucket == 4
                # Aucun stock, aucun fournisseur — bloquant, force decision metier
                summary["missing"] += 1

        # Creer 2-3 RFQ groupees par fournisseur (parmi les `to_order`)
        rfq_count = 0
        rfq_states = ["draft", "sent", "purchase"]
        for idx, (partner_id, items) in enumerate(rfq_products_by_supplier.items()):
            if rfq_count >= 5:
                break
            try:
                po = Purchase.create({
                    "partner_id": partner_id,
                    "origin": "Seed test magasin %s" % variant.display_name,
                    "order_line": [
                        (0, 0, {
                            "product_id": p.id,
                            "product_qty": qty,
                            "name": p.display_name,
                            "price_unit": 10.0,
                        })
                        for p, qty in items[:6]
                    ],
                })
                # Avancer dans l'etat pour varier l'affichage approvisionnement
                target_state = rfq_states[idx % len(rfq_states)]
                if target_state == "sent":
                    po.write({"state": "sent"})
                elif target_state == "purchase":
                    try:
                        po.button_confirm()
                    except Exception:
                        po.write({"state": "purchase"})
                rfq_count += 1
            except Exception as e:
                summary.setdefault("rfq_errors", []).append(str(e))

        summary["rfq_created"] = rfq_count
        summary["variant"] = variant.display_name
        summary["nb_lines"] = len(seen_products)
        return summary

    # ---- Actions magasin (decision inline sur card constructibilite)
    @api.model
    def magasin_confirm_assembly_preparation(self, variant_id, line_choices, quantity=1):
        """Augustin 2026-05-03 — Endpoint appele depuis la card
        constructibilite (vue tableau inline) pour confirmer la preparation.

        :param variant_id: id du product.product variant moteur
        :param line_choices: liste de dicts
            [{"product_id": int, "source": "neuf|rectifie|rectifier|commander|attente"}]
        :param quantity: nombre de moteurs a preparer (default 1)
        :returns:
          Cas 1 : que des `neuf/rectifie/attente` -> action wizard reconstruction
          (1 onglet courant). L'utilisateur valide, MO assemblage cree.

          Cas 2 : `commander` ou `rectifier` presents -> structure multi-open
          {
            "type": "engine.dashboard.multi_open",
            "tabs": [{"model", "id", "label"}],
            "summary": "X RFQ + Y picking rectif crees",
          }
          Le front ouvre 1 onglet par RFQ/PO + 1 onglet pour le picking rectif.
          PAS de MO assemblage lancee (pieces pas encore dispo).

        Les lignes `attente` sont ignorees (pendantes pour traitement
        ulterieur) — elles n'empechent pas l'action sur les autres lignes.

        Augustin 2026-05-03 (fix 13.57) : refonte dispatch cumulative
        (avant : exclusif, ouvrait 1 seul truc). Permet d'ouvrir simultane-
        ment 1 onglet par RFQ fournisseur + 1 onglet pour le picking rectif.
        """
        Variant = self.env["product.product"].browse(variant_id)
        if not Variant.exists():
            raise UserError(_("Variant moteur introuvable."))

        line_choices = line_choices or []
        order_choices = [c for c in line_choices if c.get("source") == "commander"]
        rectif_choices = [c for c in line_choices if c.get("source") == "rectifier"]

        tabs = []
        summary_parts = []
        skipped_no_supplier = []

        # 1. Commander -> 1 RFQ par fournisseur
        if order_choices:
            created_pos, skipped_no_supplier = self._magasin_create_rfqs_records(
                Variant, order_choices,
            )
            for po in created_pos:
                tabs.append({
                    "model": "purchase.order",
                    "id": po.id,
                    "label": _("RFQ — %s") % po.partner_id.display_name,
                })
            if created_pos:
                summary_parts.append(_("%s RFQ creee(s)") % len(created_pos))

        # 2. Rectifier -> 1 picking interne Magasin -> Rectification
        if rectif_choices:
            picking = self._magasin_create_rectif_picking(Variant, rectif_choices)
            if picking:
                tabs.append({
                    "model": "stock.picking",
                    "id": picking.id,
                    "label": _("Picking rectif (%s mouvement(s))") % len(picking.move_ids),
                })
                summary_parts.append(_("1 picking rectif"))

        # 3. Cas "tout neuf/rectifie/attente" -> wizard reconstruction
        if not order_choices and not rectif_choices:
            tmpl = Variant.product_tmpl_id
            if hasattr(tmpl, "open_reconstruction_wizard"):
                return tmpl.open_reconstruction_wizard()
            # v19.0.33.0.149 (Augustin 2026-05-26) — `views` OBLIGATOIRE en
            # Odoo 19. action_service.js:442 fait `action.views.map(...)`
            # sans guard → "Cannot read properties of undefined (reading
            # 'map')" sur le front si on omet la clé.
            return {
                "type": "ir.actions.act_window",
                "res_model": "engine.reconstruction.wizard",
                "view_mode": "form",
                "views": [[False, "form"]],
                "target": "new",
                "context": {
                    "default_product_template_id": tmpl.id,
                    "default_quantity": quantity or 1,
                },
            }

        if not tabs:
            # Aucune ressource creee (ex : seulement des `commander` sans
            # fournisseur, tous skipped). Notification + UserError pour que le
            # front l'affiche.
            msg = _("Rien a creer.")
            if skipped_no_supplier:
                msg += " " + _("Pieces ignorees (pas de fournisseur) : %s") % ", ".join(
                    skipped_no_supplier[:5],
                )
            raise UserError(msg)

        # v19.0.38.158.0 (Lot 2 drop chariots) — le flag chariot
        # `assembly_prep_started` (qui faisait basculer le chariot matching
        # entre les colonnes du Kanban magasin) n'est plus posé : Kanban
        # chariots supprimé, plus de chariots logiciels.

        summary = _(" + ").join(summary_parts) if summary_parts else _("Preparation enregistree")
        if skipped_no_supplier:
            summary += " " + _("(%s piece(s) sans fournisseur ignoree(s))") % len(
                skipped_no_supplier,
            )
        return {
            "type": "engine.dashboard.multi_open",
            "tabs": tabs,
            "summary": summary,
        }

    @api.model
    def _magasin_create_rfqs_records(self, variant, order_choices):
        """Cree des RFQ (PO draft) groupes par fournisseur principal.
        Augustin 2026-05-03 (fix 13.57) : variante de
        `_magasin_create_rfqs_from_choices` qui retourne directement le
        recordset des POs crees + la liste des produits skippes (sans
        fournisseur), au lieu d'une `ir.actions.act_window`.
        """
        from collections import defaultdict
        Purchase = self.env["purchase.order"]
        Product = self.env["product.product"]
        by_supplier = defaultdict(list)
        skipped_no_supplier = []
        for choice in order_choices:
            product = Product.browse(choice.get("product_id"))
            if not product.exists():
                continue
            seller = product.seller_ids[:1]
            if not seller:
                skipped_no_supplier.append(product.display_name)
                continue
            qty = float(choice.get("qty_to_order") or choice.get("qty_required") or 1.0)
            by_supplier[seller.partner_id.id].append((product, qty))

        created = Purchase.browse()
        for partner_id, items in by_supplier.items():
            po = Purchase.create({
                "partner_id": partner_id,
                "origin": _("Magasin — Preparation %s") % variant.display_name,
                "order_line": [
                    (0, 0, {
                        "product_id": p.id,
                        "product_qty": qty,
                        "name": p.display_name,
                    })
                    for p, qty in items
                ],
            })
            created |= po
        return created, skipped_no_supplier

    @api.model
    def search_of(self, query, limit=20):
        """Augustin 2026-05-03 (S5) — Recherche autocomplete sur OF moteur
        utilisée par le composant OfFilterAutocomplete des sub-dashboards
        atelier (Démontage / Usinage / Assemblage).

        :param query: texte tapé par l'utilisateur (ex "0058", "M97")
        :param limit: nb max de résultats (défaut 20)
        :returns: liste de dicts {id, name, dossier_name, partner_name, motor_ref}
        """
        if not query or not query.strip():
            return []
        Production = self.env["engine.refurbish.order"]
        # Filtre : OF moteur actifs uniquement (production_id avec lot_id),
        # name/dossier ilike query
        domain = [
            ("lot_id", "!=", False),
            ("state", "in", ["draft", "confirmed", "in_progress"]),
            "|", "|", "|",
            ("name", "ilike", query),
            ("dossier_id.name", "ilike", query),
            ("lot_id.name", "ilike", query),
            ("dossier_id.partner_id.name", "ilike", query),
        ]
        productions = Production.search(domain, limit=limit, order="create_date desc")
        return [{
            "id": p.id,
            "name": p.name or "",
            "dossier_name": p.dossier_id.name if p.dossier_id else "",
            "partner_name": (
                p.dossier_id.partner_id.display_name
                if p.dossier_id and p.dossier_id.partner_id else ""
            ),
            "motor_ref": p.lot_id.name if p.lot_id else "",
        } for p in productions]

    @api.model
    def magasin_open_wo_dispatch(self, workorder_id):
        """Augustin 2026-05-03 (S3) : ouvre le wizard de dispatch d'un WO
        d'usinage depuis la carte chariot col 2 du Kanban magasin.

        L'opérateur clique sur un bouton WO -> form wizard pre-remplie avec
        date+user defaults. Au confirm : pose date_start + user_id sur le
        WO, confirm MO si draft, set scheduling_state=planned.
        """
        # v19.0.38.142.0 (Augustin 2026-06-08) — l'ancien wizard de dispatch
        # (engine.wo.dispatch.wizard, retiré au drop mrp v38.16) est remplacé par
        # l'ouverture directe du CRÉNEAU planning de l'opération : la date et
        # l'opérateur se modifient sur le slot (source de vérité du planning, cf
        # is_planned qui le lit). Plus de toast « indisponible ».
        op = self.env["engine.refurbish.operation"].browse(workorder_id)
        if not op.exists():
            return False
        slot = op.planning_slot_id
        if not slot:
            op._ensure_planning_slot()
            slot = op.planning_slot_id
        if slot:
            return {
                "type": "ir.actions.act_window",
                "name": _("Planifier l'opération"),
                "res_model": "planning.slot",
                "res_id": slot.id,
                "view_mode": "form",
                "target": "new",
            }
        # Repli : pas de créneau résoluble → ouvrir l'OF pour gérer l'opération.
        return {
            "type": "ir.actions.act_window",
            "name": _("Ordre de reconditionnement"),
            "res_model": "engine.refurbish.order",
            "res_id": op.refurbish_order_id.id,
            "view_mode": "form",
            "target": "current",
        }

    # v19.0.38.158.0 (Lot 2 drop chariots) — magasin_validate_chariot_arrival
    # SUPPRIMÉ : il lisait/écrivait des champs chariot de stock.package
    # (engine_magasin_arrived, engine_pending_arrival_dest_id) depuis l'onglet
    # Chariots du dashboard magasin, lui-même retiré.

    @api.model
    def magasin_validate_rebut_transfer(self, picking_id):
        """v19.0.37.4.0 (Inc 4 refonte page blanche, P6) — Le magasinier valide
        l'arrivée au Rebut des pièces verdict=remplacer.

        Le picking interne Atelier → Rebut a été créé en 'assigned' au finish du
        sablage (mrp.workorder._engine_scrap_replace_lots_at_finish). Ici on le
        valide (button_validate natif) : les pièces sortent du chariot vers le
        Rebut, proprement (plain move, owner conservé, pas de quant fantôme).

        Idempotent : no-op si déjà fait (done) ou introuvable.
        """
        picking = self.env["stock.picking"].browse(picking_id)
        if not picking.exists():
            raise UserError(_("Transfert Rebut introuvable."))
        if picking.state == "done":
            return True
        picking.with_context(
            engine_inter_wo_system_action=True,
            skip_backorder=True,
            picking_ids_not_to_backorder=picking.ids,
        ).button_validate()
        return True

    # v19.0.38.158.0 (Lot 2 drop chariots, Augustin 2026-06-08) — 4 endpoints
    # RPC chariot SUPPRIMÉS (onglet « Chariots » du dashboard magasin retiré,
    # plus de chariots logiciels) :
    #   - magasin_send_chariot_to_fabrication
    #   - magasin_open_assembly_prep_wizard
    #   - magasin_send_chariot_to_rectif
    #   - magasin_assign_empty_chariot
    # Tous lisaient/écrivaient stock.package (dossier_id chariot, state,
    # action_send_to_fabrication, …). Les méthodes JS qui les appelaient sont
    # retirées de sub_magasin.js.

    @api.model
    def _magasin_create_rectif_picking(self, variant, rectif_choices):
        """Cree directement un picking interne Magasin -> Rectification
        pour les lots `repair_state='to_repair'` des produits choisis.
        Augustin 2026-05-03 (fix 13.57) : reproduit la logique de
        `engine.send.to.rectification.wizard.action_create_picking` sans
        ouvrir le wizard, pour permettre la dispatch cumulative en multi-
        onglets.
        """
        Lot = self.env["stock.lot"]
        Product = self.env["product.product"]
        Picking = self.env["stock.picking"]

        company = self.env.company
        src_location = getattr(company, "engine_location_magasin_id", False)
        dst_location = getattr(company, "engine_location_rectification_id", False)
        if not src_location or not dst_location:
            raise UserError(_(
                "Les emplacements Magasin / Rectification ne sont pas "
                "configures sur la societe.",
            ))

        # Collecte des lots a envoyer (limit par produit selon qty manquante)
        lots_to_send = Lot.browse()
        for choice in rectif_choices:
            product = Product.browse(choice.get("product_id"))
            if not product.exists():
                continue
            qty_required = float(choice.get("qty_required") or 1.0)
            qty_neuf = float(choice.get("qty_neuf_available") or 0.0)
            qty_rect = float(choice.get("qty_rectifie_available") or 0.0)
            limit = max(int(qty_required - qty_neuf - qty_rect), 1)
            product_lots = Lot.search([
                ("product_id", "=", product.id),
                ("repair_state", "=", "to_repair"),
            ], limit=limit)
            lots_to_send |= product_lots

        if not lots_to_send:
            return Picking.browse()

        picking_type = self.env["stock.picking.type"].search(
            [
                ("code", "=", "internal"),
                ("warehouse_id.company_id", "=", company.id),
            ],
            limit=1,
        )
        if not picking_type:
            raise UserError(_("Aucun type de transfert interne configure."))

        moves = []
        for lot in lots_to_send:
            quants = self.env["stock.quant"].search([
                ("lot_id", "=", lot.id),
                ("location_id", "=", src_location.id),
                ("quantity", ">", 0),
            ], limit=1)
            qty = quants.quantity if quants else 1.0
            moves.append((0, 0, {
                "product_id": lot.product_id.id,
                "product_uom_qty": qty,
                "product_uom": lot.product_id.uom_id.id,
                "location_id": src_location.id,
                "location_dest_id": dst_location.id,
            }))

        picking = Picking.create({
            "picking_type_id": picking_type.id,
            "location_id": src_location.id,
            "location_dest_id": dst_location.id,
            "origin": _("Magasin — Preparation rectif %s") % variant.display_name,
            "move_ids": moves,
        })
        picking.action_confirm()
        return picking

    @api.model
    def _magasin_create_rfqs_from_choices(self, variant, order_choices):
        """Cree des RFQ pour les produits selectionnes 'commander'.
        Groupe par fournisseur principal, ignore les produits sans
        fournisseur (notification visible cote front, non bloquant).
        """
        from collections import defaultdict
        Purchase = self.env["purchase.order"]
        Product = self.env["product.product"]
        by_supplier = defaultdict(list)
        skipped_no_supplier = []
        for choice in order_choices:
            product = Product.browse(choice.get("product_id"))
            if not product.exists():
                continue
            seller = product.seller_ids[:1]
            if not seller:
                skipped_no_supplier.append(product.display_name)
                continue
            qty = float(choice.get("qty_to_order") or choice.get("qty_required") or 1.0)
            by_supplier[seller.partner_id.id].append((product, qty))

        if not by_supplier:
            msg = _("Aucun fournisseur principal sur les pièces sélectionnées.")
            if skipped_no_supplier:
                msg += " " + _("Pièces ignorées : %s") % ", ".join(skipped_no_supplier[:5])
            raise UserError(msg)

        created = Purchase.browse()
        for partner_id, items in by_supplier.items():
            po = Purchase.create({
                "partner_id": partner_id,
                "origin": _("Magasin — Préparation %s") % variant.display_name,
                "order_line": [
                    (0, 0, {
                        "product_id": p.id,
                        "product_qty": qty,
                        "name": p.display_name,
                    })
                    for p, qty in items
                ],
            })
            created |= po
        return {
            "type": "ir.actions.act_window",
            "name": _("RFQ créées (%s)") % len(created),
            "res_model": "purchase.order",
            "view_mode": "list,form",
            "views": [[False, "list"], [False, "form"]],
            "domain": [("id", "in", created.ids)],
            "target": "current",
        }

    @api.model
    def _magasin_open_rectif_from_choices(self, variant, rectif_choices):
        """Ouvre le wizard envoi-rectification prerempli avec les lots
        `to_repair` des produits choisis."""
        Lot = self.env["stock.lot"]
        Product = self.env["product.product"]
        lots = Lot.browse()
        for choice in rectif_choices:
            product = Product.browse(choice.get("product_id"))
            if not product.exists():
                continue
            qty_required = float(choice.get("qty_required") or 1.0)
            qty_neuf = float(choice.get("qty_neuf_available") or 0.0)
            qty_rect = float(choice.get("qty_rectifie_available") or 0.0)
            limit = max(int(qty_required - qty_neuf - qty_rect), 1)
            product_lots = Lot.search([
                ("product_id", "=", product.id),
                ("repair_state", "=", "to_repair"),
            ], limit=limit)
            lots |= product_lots
        if not lots:
            raise UserError(_(
                "Aucun lot 'à rectifier' trouvé pour les produits sélectionnés.",
            ))
        return {
            "type": "ir.actions.act_window",
            "name": _("Envoyer en rectification"),
            "res_model": "engine.send.to.rectification.wizard",
            "view_mode": "form",
            "views": [[False, "form"]],
            "target": "new",
            "context": {
                "default_is_pool_rectif": True,
                "default_lot_ids": [(6, 0, lots.ids)],
                "magasin_motor_variant_id": variant.id,
            },
        }

    @api.model
    def magasin_open_assembly_preparation_wizard(self, variant_id, quantity=1):
        """Augustin 2026-05-03 (Option C) : ouvre le wizard de preparation
        assemblage pour un variant moteur depuis le dashboard magasin.

        Le wizard affiche par ligne BOM les 3 stocks (Neuf/Rectifie/A
        rectifier) + dispo fournisseur, et laisse le magasin choisir la
        source par ligne (radio). Le bouton "Confirmer la preparation"
        applique les choix selectionnes.
        """
        Wizard = self.env["engine.assembly.preparation.wizard"]
        return Wizard.open_for_variant(variant_id, quantity=quantity or 1)

    @api.model
    def magasin_launch_assembly(self, motor_template_id):
        """Bouton "Lancer l'assemblage" : ouvre le wizard de reconstruction
        sur le moteur. Pour les moteurs deja constructibles (toutes pieces
        dispo). Reutilise `open_reconstruction_wizard` existant.
        """
        Tmpl = self.env["product.template"].browse(motor_template_id)
        if not Tmpl.exists():
            return False
        if hasattr(Tmpl, "open_reconstruction_wizard"):
            return Tmpl.open_reconstruction_wizard()
        # Fallback : ouvrir directement la fiche template
        return {
            "type": "ir.actions.act_window",
            "res_model": "product.template",
            "res_id": motor_template_id,
            "views": [[False, "form"]],
            "target": "current",
        }

    @api.model
    def magasin_launch_rectif_then_assembly(self, motor_template_id):
        """Bouton "Lancer rectif + assemblage" : ouvre le wizard de
        rectification pre-rempli avec les lots `repair_state='to_repair'`
        des produits du moteur. Le magasinier valide -> picking rectif cree.
        L'assemblage se lancera ensuite manuellement quand les pieces
        rectifiees reviennent (suivi via dashboard chariots).
        """
        Tmpl = self.env["product.template"].browse(motor_template_id)
        if not Tmpl.exists():
            return False
        breakdown = self._compute_motor_parts_breakdown(Tmpl)
        product_ids = [p["id"] for p in breakdown["to_repair"]]
        Lot = self.env["stock.lot"]
        lots_to_repair = Lot.search([
            ("product_id", "in", product_ids),
            ("repair_state", "=", "to_repair"),
        ]) if "repair_state" in Lot._fields else Lot.browse()
        return {
            "type": "ir.actions.act_window",
            "name": _("Envoyer en rectification"),
            "res_model": "engine.send.to.rectification.wizard",
            "view_mode": "form",
            "views": [[False, "form"]],
            "target": "new",
            "context": {
                "default_is_pool_rectif": True,
                "default_lot_ids": [(6, 0, lots_to_repair.ids)],
                "magasin_motor_template_id": motor_template_id,
            },
        }

    @api.model
    def magasin_launch_rfq_rectif_assembly(self, motor_template_id):
        """Bouton "Lancer RFQ + rectif + assemblage" : agrege les pieces
        a commander par fournisseur, cree une RFQ par fournisseur, et
        retourne l'action liste des RFQ creees pour validation magasin.
        L'utilisateur enchainera ensuite avec rectif puis assemblage.
        """
        Tmpl = self.env["product.template"].browse(motor_template_id)
        if not Tmpl.exists():
            return False
        breakdown = self._compute_motor_parts_breakdown(Tmpl)
        # Aggregate by supplier
        from collections import defaultdict
        by_supplier = defaultdict(list)
        for entry in breakdown["to_order"]:
            product = self.env["product.product"].browse(entry["id"])
            seller = product.seller_ids[:1]
            if seller:
                by_supplier[seller.partner_id.id].append({
                    "product_id": entry["id"],
                    "qty_missing": entry["qty_missing"],
                })
        if not by_supplier:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("RFQ"),
                    "message": _("Aucun fournisseur configure pour les pieces manquantes."),
                    "type": "warning",
                },
            }
        # Crea les RFQ
        Purchase = self.env["purchase.order"]
        created_rfqs = Purchase.browse()
        for supplier_id, products in by_supplier.items():
            rfq = Purchase.create({
                "partner_id": supplier_id,
                "origin": _("Magasin — Lancer RFQ moteur %s") % Tmpl.name,
                "order_line": [
                    (0, 0, {
                        "product_id": p["product_id"],
                        "product_qty": p["qty_missing"],
                        "name": self.env["product.product"].browse(p["product_id"]).display_name,
                    })
                    for p in products
                ],
            })
            created_rfqs |= rfq
        return {
            "type": "ir.actions.act_window",
            "name": _("RFQ creees (%s)") % len(created_rfqs),
            "res_model": "purchase.order",
            "view_mode": "list,form",
            "views": [[False, "list"], [False, "form"]],
            "domain": [("id", "in", created_rfqs.ids)],
            "target": "current",
        }

    # ----------------------------------------------------------------
    # GOAL 3 Option A (Augustin 2026-06-01) — 3 boutons d'action inline
    # sur la carte moteur ES de l'onglet Constructibilité. Chaque méthode
    # instancie le wizard engine.reconstruction.wizard (source de vérité du
    # breakdown BOM + actions RFQ/MO) et délègue à son action métier, en
    # renvoyant l'ir.actions résultant (form du PO / de la MO) que le JS
    # passe à action.doAction. NE PAS dupliquer la logique du wizard ici.
    # ----------------------------------------------------------------
    def _card_reconstruction_wizard(self, tmpl_id):
        """Instancie le wizard reconstruction pour un product.template moteur.

        Retourne le wizard (recordset) ou lève UserError si le template est
        invalide. Le wizard recalcule constructibility_state + breakdown via
        ses computed, donc pas besoin de passer d'état ici.
        """
        Tmpl = self.env["product.template"].browse(tmpl_id)
        if not tmpl_id or not Tmpl.exists():
            raise UserError(_("Type de moteur introuvable."))
        return self.env["engine.reconstruction.wizard"].create({
            "product_template_id": Tmpl.id,
        })

    @api.model
    def action_card_buy_missing(self, tmpl_id):
        """Bouton « Acheter les pièces manquantes » de la carte moteur ES.

        Délègue à engine.reconstruction.wizard.action_create_rfq (amélioré
        GOAL 3 : crée RFQ groupées par fournisseur pour toutes les pièces
        qty_missing>0 avec seller + activité To-Do à l'acheteur). Retourne
        l'action form du premier PO créé, ou une notification si rien à faire.
        """
        wiz = self._card_reconstruction_wizard(tmpl_id)
        try:
            return wiz.action_create_rfq()
        except UserError as e:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("Achat pièces"),
                    "message": e.args[0] if e.args else _("Aucune pièce à commander."),
                    "type": "warning",
                },
            }

    @api.model
    def action_card_send_rectif(self, tmpl_id):
        """Bouton « Envoyer en rectif » de la carte moteur ES.

        FAB-ES-2 (Augustin GOAL 3) — rectif DÉCOUPLÉE de la fabrication :
        « envoyer des pièces en rectif tant qu'elles ne sont pas prêtes, puis
        fab direct une fois prêtes ». On ouvre le wizard
        engine.send.to.rectification.wizard en mode POOL (is_pool_rectif=True,
        sans dossier/chariot), pré-rempli avec les lots repair_state='to_repair'
        des pièces de la BOM du moteur. Le magasinier choisit le rectifieur +
        la date de retour et confirme : un picking interne Magasin →
        Rectification est créé, SANS lancer la fab. Les pièces reviendront
        'repaired' dans le pool (bucket 'rectifié') → le bouton « Lancer la
        fabrication » s'activera ensuite.
        """
        wiz = self._card_reconstruction_wizard(tmpl_id)
        bom = wiz._get_bom()
        Lot = self.env["stock.lot"]
        lots = Lot
        if bom and bom.bom_line_ids.product_id:
            lots = Lot.search([
                ("product_id", "in", bom.bom_line_ids.product_id.ids),
                ("repair_state", "=", "to_repair"),
            ])
        if not lots:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("Rectification"),
                    "message": _(
                        "Aucune pièce à rectifier (aucun lot « à rectifier ») "
                        "pour ce moteur."
                    ),
                    "type": "info",
                },
            }
        rectif_wiz = self.env["engine.send.to.rectification.wizard"].create({
            "is_pool_rectif": True,
            "lot_ids": [(6, 0, lots.ids)],
        })
        return {
            "type": "ir.actions.act_window",
            "name": _("Envoyer en rectification"),
            "res_model": "engine.send.to.rectification.wizard",
            "res_id": rectif_wiz.id,
            "view_mode": "form",
            "views": [[False, "form"]],
            "target": "new",
        }

    @api.model
    def action_card_launch_fab(self, tmpl_id):
        """Bouton « Lancer la fabrication » de la carte moteur ES.

        Délègue à engine.reconstruction.wizard.action_create_assembly_mo
        (crée la MO de reconstruction quand constructibility_state ==
        'buildable'). Si l'état est 'mixed', on lance la MO + WO rectif.
        Retourne l'action form de la MO créée.
        """
        wiz = self._card_reconstruction_wizard(tmpl_id)
        state = wiz.constructibility_state
        try:
            if state == "buildable":
                return wiz.action_create_assembly_mo()
            if state == "mixed":
                return wiz.action_create_mixed_mo()
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("Fabrication"),
                    "message": _(
                        "Moteur non assemblable : il manque des pièces. "
                        "Commandez-les avant de lancer la fabrication."
                    ),
                    "type": "warning",
                },
            }
        except UserError as e:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("Fabrication"),
                    "message": e.args[0] if e.args else _("Action impossible."),
                    "type": "warning",
                },
            }

    # ----------------------------------------------------------------
    # Sous-dashboard Reception (open)
    # ----------------------------------------------------------------
    @api.model
    def _get_reception_payload(self, filters):
        """Moteurs entrants + pieces fournisseurs + KPIs reception."""
        from datetime import timedelta
        Picking = self.env["stock.picking"]
        today = fields.Date.today()

        moteurs = Picking.search_read(
            [
                ("picking_type_id.code", "=", "incoming"),
                ("dossier_id", "!=", False),
                ("state", "in", ["draft", "confirmed", "assigned", "partially_available"]),
            ],
            ["id", "name", "partner_id", "scheduled_date", "state",
             "dossier_id", "motor_model_id"],
            order="scheduled_date asc",
            limit=50,
        )

        # KPIs
        a_receptionner_semaine = sum(
            1 for m in moteurs
            if m.get("scheduled_date") and str(m["scheduled_date"])[:10] <= str(today + timedelta(days=7))
        )
        en_retard = sum(
            1 for m in moteurs
            if m.get("scheduled_date") and str(m["scheduled_date"])[:10] < str(today)
        )
        recus_aujourd_hui = Picking.search_count([
            ("picking_type_id.code", "=", "incoming"),
            ("dossier_id", "!=", False),
            ("state", "=", "done"),
            ("date_done", ">=", str(today)),
        ])

        return {
            "moteurs_a_receptionner": moteurs,
            "pieces_fournisseurs": Picking.search_read(
                [
                    ("picking_type_id.code", "=", "incoming"),
                    ("purchase_id", "!=", False),
                    ("state", "in", ["assigned", "partially_available"]),
                ],
                ["id", "name", "partner_id", "scheduled_date", "origin"],
                limit=30,
            ),
            "kpis": {
                "to_receive_week": a_receptionner_semaine,
                "late": en_retard,
                "received_today": recus_aujourd_hui,
            },
        }

    # ================================================================
    # Refonte 2026-05-02 — Sous-dashboards par secteur metier (7 espaces)
    # ================================================================
    # Mapping workcenter xml_id -> code logique utilise par les sub-dashboards.
    # Augustin 2026-05-02 (fix dashboard onglet Tous postes) : xml_ids
    # corriges car j'avais devine les noms (workcenter_demontage_moteur,
    # workcenter_sablage_moteur) au lieu d'utiliser les vrais xml_ids
    # historiques (workcenter_diagnostic_moteur, workcenter_motor_sanding).
    # Cf ir.model.data module='octavize_check_engine' model='mrp.workcenter'.
    # v3.24-g (2026-05-15) : workcenter_metrology_moteur (metr) +
    # workcenter_test_qualite (qual) supprimés. Le métrologie est intégré
    # au WO Valorisation (demo), le CQ Final est fait à la fin du WO
    # Fabrication (mont).
    # v19.0.38.142.0 (2026-06-08) — POST-DROP MRP : les anciens postes mrp
    # (xmlid workcenter_diagnostic_moteur / _motor_sanding / …) ont été PURGÉS
    # à la désinstallation de mrp (migration 38.13). Le dashboard les résolvait
    # encore par xmlid via env.ref → False → AUCUN poste résolu → onglets
    # Diagnostique/Usinage/Assemblage VIDES (0 colonne, 0 carte). Les postes
    # vivent désormais sur engine.workcenter (codes DEM/SABL/RECT/ASSY, créés
    # lazy par res.company._get_engine_workcenter). On mappe les codes LOGIQUES
    # du dashboard vers ces codes réels (1 type d'étape = 1 poste).
    _DASHBOARD_WC_LOGICAL_TO_CODE = {
        "demo": "DEM",   # Diagnostic / Démontage (operation_type decompose)
        "sand": "SABL",  # Sablage
        "usin": "RECT",  # Rectification (ancienne fusion usinage/rectif)
        "mont": "ASSY",  # Fabrication / Assemblage / Montage
    }
    _DASHBOARD_WC_CODE_TO_LOGICAL = {
        v: k for k, v in _DASHBOARD_WC_LOGICAL_TO_CODE.items()
    }

    @api.model
    def _resolve_date_range(self, date_range):
        """Augustin 2026-05-03 (S7) — Helper qui transforme un dict
        `{preset, date_from, date_to}` (provenant du SmartFilterBar dates)
        en tuple `(datetime_from, datetime_to)`.

        Presets supportés :
          - "today"   : aujourd'hui (00:00 → 23:59:59)
          - "week"    : 7 derniers jours
          - "month"   : 30 derniers jours
          - "quarter" : trimestre courant (Q1/Q2/Q3/Q4)
          - "all"     : pas de filtre (retourne (None, None))
          - "custom"  : utilise date_from / date_to du dict

        :param date_range: dict ou None
        :returns: (datetime|None, datetime|None)
        """
        if not date_range or not isinstance(date_range, dict):
            return (None, None)
        from datetime import datetime, timedelta, time

        preset = date_range.get("preset") or "all"
        if preset == "all":
            return (None, None)

        today = fields.Date.today()
        if preset == "today":
            dt_from = datetime.combine(today, time.min)
            dt_to = datetime.combine(today, time.max)
        elif preset == "week":
            dt_from = datetime.combine(today - timedelta(days=7), time.min)
            dt_to = datetime.combine(today, time.max)
        elif preset == "month":
            dt_from = datetime.combine(today - timedelta(days=30), time.min)
            dt_to = datetime.combine(today, time.max)
        elif preset == "quarter":
            month = today.month
            q_start_month = ((month - 1) // 3) * 3 + 1
            quarter_start = today.replace(month=q_start_month, day=1)
            dt_from = datetime.combine(quarter_start, time.min)
            dt_to = datetime.combine(today, time.max)
        elif preset == "custom":
            df = date_range.get("date_from") or ""
            dt = date_range.get("date_to") or ""
            try:
                dt_from = (
                    datetime.combine(fields.Date.from_string(df), time.min)
                    if df else None
                )
            except Exception:
                dt_from = None
            try:
                dt_to = (
                    datetime.combine(fields.Date.from_string(dt), time.max)
                    if dt else None
                )
            except Exception:
                dt_to = None
        else:
            return (None, None)
        return (dt_from, dt_to)

    @api.model
    def _resolve_planning_window(self, date_range, anchor_offset=0, view_mode="day"):
        """14.75 — Helper planning OWL inline.

        Mode (jour/semaine) choisi par l'utilisateur via toggle au-dessus du
        planning. La periode (date_range) determine la duree totale couverte.
        Le nombre de buckets = duree / taille_bucket.

        :param date_range: dict {preset, date_from, date_to}
        :param anchor_offset: decalage entier (pour fleches navigation)
        :param view_mode: 'day' ou 'week' (controle utilisateur)
        :returns: dict {mode, start_date, end_date, buckets:[{label,date,date_end}]}
        """
        from datetime import timedelta

        today = fields.Date.today()
        days_short = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"]
        if view_mode not in ("day", "week"):
            view_mode = "day"

        preset = (date_range or {}).get("preset") if isinstance(date_range, dict) else "week"

        # Calcule duree totale en jours selon preset
        if preset == "today":
            span_days = 1
        elif preset == "week":
            span_days = 7
        elif preset == "month":
            span_days = 30
        elif preset == "quarter":
            span_days = 90
        elif preset == "all":
            span_days = 365
        elif preset == "custom":
            df = (date_range or {}).get("date_from") or ""
            dt = (date_range or {}).get("date_to") or ""
            try:
                d_from = fields.Date.from_string(df) if df else today
                d_to = fields.Date.from_string(dt) if dt else (d_from + timedelta(days=7))
                span_days = max(1, (d_to - d_from).days + 1)
            except Exception:
                span_days = 7
        else:
            span_days = 7

        # Determine taille bucket et nombre total selon mode + periode
        if view_mode == "day":
            total_buckets = span_days
            bucket_days = 1
        else:  # week
            total_buckets = max(1, (span_days + 6) // 7)  # ceil
            bucket_days = 7

        # 14.77 : Ancrage sur le LUNDI de la semaine courante (au lieu de
        # today). Les jours passes de la semaine s'affichent. Pour "today"
        # singleton, on reste sur today.
        if preset == "today":
            base_anchor = today
            # singleton : pas de week-anchor
        elif view_mode == "week":
            # Semaine commence lundi (weekday=0). Anchor sur lundi semaine
            # courante. has_prev/has_next geres ci-dessous.
            base_anchor = today - timedelta(days=today.weekday())
        else:
            # view_mode == "day" : anchor sur lundi de la semaine courante.
            # En vue jour, on commence le bucket sur lundi pour montrer les
            # jours passes de la semaine.
            base_anchor = today - timedelta(days=today.weekday())

        # Pagination : max 4 lignes de cards visibles a la fois.
        # On vise ~5 colonnes par ligne (cards ~180px sur viewport ~1100px).
        # WINDOW = 4 * 5 = 20 buckets par page.
        WINDOW = 20

        # Page courante : anchor_offset = 0 (semaine/jour courant),
        # +1 = page suivante, -1 = page precedente.
        page_shift_days = anchor_offset * WINDOW * bucket_days
        anchor_date = base_anchor + timedelta(days=page_shift_days)
        n_visible = min(WINDOW, max(1, total_buckets))

        buckets = []
        for i in range(n_visible):
            b_start = anchor_date + timedelta(days=i * bucket_days)
            b_end = b_start + timedelta(days=bucket_days - 1)
            is_today = (b_start <= today <= b_end)
            is_past = b_end < today
            if view_mode == "day":
                label = days_short[b_start.weekday()] + " " + str(b_start.day)
            else:  # week
                label = "S" + str(b_start.isocalendar()[1])
            buckets.append({
                "label": label,
                "date": str(b_start),
                "date_end": str(b_end),
                "is_today": is_today,
                "is_past": is_past,
            })

        # Navigation : on autorise jusqu'a 10 pages en arriere et 10 en avant
        # par rapport a la semaine courante.
        has_prev = anchor_offset > -10
        has_next = anchor_offset < 10 or n_visible == WINDOW

        return {
            "mode": view_mode,
            "start_date": buckets[0]["date"] if buckets else str(today),
            "end_date": buckets[-1]["date_end"] if buckets else str(today),
            "buckets": buckets,
            "total": max(total_buckets, n_visible),
            "anchor_offset": anchor_offset,
            "window_size": WINDOW,
            "has_prev": has_prev,
            "has_next": has_next,
        }

    @api.model
    def _build_planning_buckets(self, window, workorders):
        """14.74 — Distribue une liste de workorders dans les buckets d'une
        fenetre de planning (resultat de _resolve_planning_window).

        :param window: dict retourne par _resolve_planning_window
        :param workorders: recordset mrp.workorder
        :returns: list de dicts {label, date, date_end, workorders[], count}
        """
        from datetime import datetime
        result = []
        for bucket in window["buckets"]:
            b_start = fields.Date.from_string(bucket["date"])
            b_end = fields.Date.from_string(bucket["date_end"])
            in_bucket = workorders.filtered(
                lambda w: w.date_start
                and b_start <= w.date_start.date() <= b_end
            )
            result.append({
                "label": bucket["label"],
                "date": bucket["date"],
                "date_end": bucket["date_end"],
                "workorders": [self._serialize_workorder(w) for w in in_bucket],
                "count": len(in_bucket),
            })
        return result

    @api.model
    def _resolve_workcenter_ids(self, codes):
        """Retourne les ids des postes engine.workcenter pour une liste de codes
        LOGIQUES dashboard (demo/sand/usin/mont).

        v19.0.38.142.0 — résolution par le champ `code` du poste (DEM/SABL/RECT/
        ASSY) au lieu des xmlid mrp purgés au drop mrp. Scopé à la société
        courante (les postes sont par société, créés lazy)."""
        real_codes = [
            self._DASHBOARD_WC_LOGICAL_TO_CODE[c]
            for c in codes
            if c in self._DASHBOARD_WC_LOGICAL_TO_CODE
        ]
        if not real_codes:
            return []
        return self.env["engine.workcenter"].search([
            ("company_id", "=", self.env.company.id),
            ("code", "in", real_codes),
        ]).ids

    @api.model
    def _dashboard_operator_wo_states(self):
        """Etats WO visibles dans les espaces operateur (Demontage / Usinage /
        Assemblage). Augustin 2026-05-03 : les operateurs ne voient QUE les
        WO actionnables (`ready` = a demarrer, `progress` = en cours).

        Sont exclus :
          - `blocked` : WO en attente DAG (predecessors not done) — passera
            automatiquement a `ready` quand le predecesseur est fini, donc
            apparaitra naturellement a ce moment.
          - `pending`/`waiting`/`cancel`/`done` : pas actionnables pour
            l'operateur.

        Le directeur de production voit les `blocked` dans son espace
        Direction production > "WO a planifier" pour pouvoir les dater.
        """
        return ["ready", "progress"]

    @api.model
    def _dashboard_operator_visible_wo_domain(self):
        """Domaine pour les WO visibles cote operateur (postes de travail).

        Augustin 2026-05-04 : en plus du state actionnable (ready/progress),
        un WO ne doit apparaitre sur les postes de travail QUE si :
          - il a une date_start posee (= planifie individuellement)
          - il a un employee_assigned_ids non vide (= operateur designe)

        Sinon il reste invisible cote atelier et apparait uniquement dans
        Direction production > 'WO a planifier' pour que le chef date +
        assigne avant de le rendre actionnable.
        """
        return [
            ("state", "in", self._dashboard_operator_wo_states()),
            ("date_start", "!=", False),
        ]

    @api.model
    def _dashboard_active_mo_domain(self, production_field="refurbish_order_id"):
        """Domaine commun : OF planifies/confirmes alimentent les tuiles.

        v28.0.11 : si la MO est state='progress' (un WO a démarré), on
        l'accepte quel que soit scheduling_state. Le scheduling_state
        est piloté par notre wizard de planification et peut rester en
        'to_plan' alors même qu'un WO a été démarré manuellement —
        c'est le state Odoo natif qui fait foi pour l'activité réelle.
        """
        Production = self.env["engine.refurbish.order"]
        if "scheduling_state" in Production._fields:
            # progress = forcément actif. confirmed = doit être planned ou running.
            return [
                '|',
                ("%s.state" % production_field, "=", "in_progress"),
                '&',
                ("%s.state" % production_field, "=", "confirmed"),
                ("%s.scheduling_state" % production_field, "in",
                 ["planned", "running"]),
            ]
        return [("%s.state" % production_field, "in", ["confirmed", "in_progress"])]

    @api.model
    def _dashboard_flow_code(self, order=False, dossier=False):
        """v19.0.39.x — code de FLUX normalisé d'une carte dashboard, utilisé
        comme classe CSS (flow-{code}) → bordure gauche colorée à la charte
        (engine.report.color / var --grev-*).

        Retourne l'un de : matching / es / usinage / garantie / magasin_batch
        (clés alignées sur flow_colors = _color_map().lower() et sur le
        workflow_type de l'OF). Priorité à l'OF (workflow_type, qui couvre la
        fabrication magasin sans dossier client), fallback sur le type_OF du
        dossier (lower). Chaîne vide si aucun flux n'est rattaché (la classe
        flow- vide est inerte côté SCSS)."""
        wf = getattr(order, "workflow_type", False) if order else False
        if wf:
            return wf
        type_of = getattr(dossier, "type_OF", False) if dossier else False
        return (type_of or "").lower()

    @api.model
    def _serialize_workorder(self, wo):
        """Format standard d'un mrp.workorder pour les cards dashboard.

        Augustin 2026-05-03 : ajout user_name + dates formatees pour les
        cards WO (le numero d'OF doit etre affiche en gros en haut, le
        nom d'operation en bas, plus user assigne + date).
        """
        # Resolution operateur : user_id sur le WO ou fallback sur la MO
        user = False
        if "user_id" in wo._fields and wo.user_id:
            user = wo.user_id
        elif wo.refurbish_order_id and wo.refurbish_order_id.user_id:
            user = wo.refurbish_order_id.user_id
        # v3.11.13 (2026-05-09) : statut GO/NO GO du dossier pour Valorisation.
        # Refus client → NO GO rouge. Sortie attente_client + dossier actif au
        # delà de attente_client/refuse → GO vert. Sinon "pending".
        dossier = wo.refurbish_order_id.dossier_id if wo.refurbish_order_id else False
        go_status = "pending"
        if dossier:
            if dossier.state == "refuse":
                go_status = "no_go"
            elif dossier.state in (
                "magasin", "magasin_reception_validee", "rectification",
                "prep_assemblage", "assemblage", "cq_final", "pret_livrer", "livre",
            ):
                go_status = "go"
        return {
            "id": wo.id,
            "name": wo.name,
            "state": wo.state,
            "refurbish_order_id": wo.refurbish_order_id.id if wo.refurbish_order_id else False,
            "production_name": wo.refurbish_order_id.name if wo.refurbish_order_id else "",
            "operation_name": wo.name or "",
            "workcenter_id": wo.workcenter_id.id if wo.workcenter_id else False,
            "workcenter_name": wo.workcenter_id.name if wo.workcenter_id else "",
            "date_start": fields.Datetime.to_string(wo.date_start) if wo.date_start else "",
            "date_start_fmt": (
                wo.date_start.strftime("%d/%m %H:%M") if wo.date_start else ""
            ),
            "date_finished": fields.Datetime.to_string(wo.date_finished) if wo.date_finished else "",
            "date_finished_fmt": (
                wo.date_finished.strftime("%d/%m %H:%M") if wo.date_finished else ""
            ),
            "user_id": user.id if user else False,
            "user_name": user.name if user else "",
            "scheduling_state": getattr(wo.refurbish_order_id, "scheduling_state", "") or "",
            # v19.0.39.x — FLUX de l'opération (matching/es/usinage/garantie/
            # magasin_batch), lu sur l'OF porteur. Pilote la bordure gauche de
            # flux de la carte (classe flow-* + var CSS --grev-*). Source =
            # workflow_type de l'OF ; fallback type_OF du dossier (lower).
            "flow": self._dashboard_flow_code(wo.refurbish_order_id, dossier),
            "dossier_id": dossier.id if dossier else False,
            "dossier_name": dossier.name if dossier else "",
            # v19.0.33.0.121 (Augustin 2026-05-25) — enrichissement card WO :
            # numéro dossier moteur + nom client + chariot affecté avec
            # couleur pour repérage atelier. L'opérateur identifie chariot/
            # moteur sans lire le n° OF (devient secondaire/petit).
            "dossier_ref": (dossier.ref if dossier else "") or "",
            "partner_name": (
                dossier.partner_id.display_name if dossier and dossier.partner_id else ""
            ),
            # v19.0.33.0.142 (Augustin 2026-05-26) — modèle moteur + statut WO.
            "motor_model_name": self._get_motor_model_name(dossier),
            **self._serialize_wo_status(wo),
            **self._serialize_dossier_chariot(dossier),
            "go_status": go_status,
            **self._engine_card_statut(wo, dossier, go_status),
        }

    @api.model
    def _engine_card_statut(self, wo, dossier, go_status):
        """v19.0.38.143.0 (Augustin 2026-06-08) — statut métier affiché en BADGE
        sur chaque carte d'opération (vue atelier simplifiée, sans filtres) :
        planifié / en cours / en attente accord client / go client / no go client.
        Dérivé de l'état de l'opération + l'état du dossier + le go_status."""
        st = wo.state
        dstate = dossier.state if dossier else False
        if dstate == "refuse" or go_status == "no_go":
            label, tone = _("No go client"), "danger"
        elif st == "progress":
            label, tone = _("En cours"), "progress"
        elif st == "blocked" and dstate == "attente_client":
            label, tone = _("Attente accord client"), "warning"
        elif st == "blocked":
            label, tone = _("En attente"), "secondary"
        elif st == "ready" and go_status == "go":
            label, tone = _("Go client"), "good"
        elif st == "ready":
            label, tone = _("Planifié"), "info"
        elif st == "done":
            label, tone = _("Terminé"), "done"
        elif st == "cancel":
            label, tone = _("Annulé"), "secondary"
        else:
            label, tone = (st or "").capitalize(), "secondary"
        return {"engine_statut_label": label, "engine_statut_tone": tone}

    @api.model
    def _get_motor_model_name(self, dossier):
        """v19.0.33.0.142 — display name du variant moteur du dossier
        (ex "Moteur M97.01 (EVO 2)"). Fallback motor_serie_id template."""
        if not dossier:
            return ""
        if dossier.motor_model_id:
            return dossier.motor_model_id.display_name or ""
        if dossier.lot_id and dossier.lot_id.motor_model_id:
            return dossier.lot_id.motor_model_id.display_name or ""
        if dossier.motor_serie_id:
            return dossier.motor_serie_id.display_name or ""
        return ""

    @api.model
    def _serialize_wo_status(self, wo):
        """v19.0.33.0.142 — label + couleur statut WO pour badge card.

        v19.0.33.0.159 (Augustin 2026-05-26) — Découpe en 2 badges
        orthogonaux pour la nouvelle UI card :
          - wo_block_label/_color : "BLOQUÉ" si state=blocked, sinon vide
          - wo_timing_label/_color : "EN RETARD" / "À FAIRE" / "EN COURS" /
            "PLANIFIÉ" / "TERMINÉ" / "ANNULÉ" selon état + date_start
        wo_status_label/_color reste exposé (compat avec ancien rendu).
        """
        result = {
            "wo_status_label": "",
            "wo_status_color": "",
            # Nouveaux : 2 badges orthogonaux pour la card refondue.
            "wo_block_label": "",
            "wo_block_color": "",
            "wo_timing_label": "",
            "wo_timing_color": "",
            # v19.0.38.194.0 (Inc M) — RAISON du blocage (texte) pour la carte :
            # ce que le gate de démarrage refuse (ex. « En attente de fourniture
            # magasin — Zone Rectif »). L'opérateur sait POURQUOI il attend.
            "wo_block_reason": "",
        }
        if not wo:
            return result
        # v19.0.38.194.0 (Inc M) — raison de blocage du gate, exposée pour les ops
        # non démarrées. Léger (1 op = 1 lecture gate ; le gate rectif fait 1
        # search_count quant). Si une raison existe, on affiche un badge « En
        # attente » même quand l'état calculé n'est pas « blocked ».
        if wo.state in ("pending", "ready", "blocked") and hasattr(
            wo, "_engine_start_blocking_reason"
        ):
            try:
                _reason = wo._engine_start_blocking_reason()
            except Exception:  # noqa: BLE001 — robustesse dashboard
                _reason = False
            if _reason:
                result["wo_block_reason"] = _reason
                if not result["wo_block_label"]:
                    result["wo_block_label"] = "En attente"
                    result["wo_block_color"] = "warning"
        from datetime import datetime
        now = datetime.now()
        late = bool(
            wo.date_start
            and wo.date_start < now
            and wo.state in ("ready", "blocked", "progress")
        )
        # Badge BLOQUÉ : visible UNIQUEMENT si state=blocked.
        if wo.state == "blocked":
            result["wo_block_label"] = "Bloqué"
            result["wo_block_color"] = "warning"
        # Badge timing.
        if wo.state == "done":
            result["wo_timing_label"] = "Terminé"
            result["wo_timing_color"] = "success"
        elif wo.state == "cancel":
            result["wo_timing_label"] = "Annulé"
            result["wo_timing_color"] = "secondary"
        elif late:
            result["wo_timing_label"] = "En retard"
            result["wo_timing_color"] = "danger"
        elif wo.state == "progress":
            result["wo_timing_label"] = "En cours"
            result["wo_timing_color"] = "success"
        elif wo.state == "ready":
            result["wo_timing_label"] = "À faire"
            result["wo_timing_color"] = "info"
        elif wo.state == "blocked":
            result["wo_timing_label"] = "Planifié"
            result["wo_timing_color"] = "secondary"
        # Compat ancien rendu (wo_status_*) — combine block + timing.
        if late and wo.state != "progress":
            result["wo_status_label"] = "En retard"
            result["wo_status_color"] = "danger"
        elif wo.state == "ready":
            result["wo_status_label"] = "À faire"
            result["wo_status_color"] = "info"
        elif wo.state == "blocked":
            result["wo_status_label"] = "Planifié"
            result["wo_status_color"] = "secondary"
        elif wo.state == "progress":
            result["wo_status_label"] = (
                "En retard" if late else "En cours"
            )
            result["wo_status_color"] = "danger" if late else "warning"
        elif wo.state == "done":
            result["wo_status_label"] = "Terminé"
            result["wo_status_color"] = "success"
        elif wo.state == "cancel":
            result["wo_status_label"] = "Annulé"
            result["wo_status_color"] = "muted"
        return result

    @api.model
    def _serialize_dossier_chariot(self, dossier):
        """v19.0.38.158.0 (Lot 2 drop chariots, Augustin 2026-06-08) — NE LIT
        PLUS de chariot (stock.package). Les chariots logiciels sont droppés
        (réservation par owner natif) ; le dashboard doit en être aveugle.

        Nouvelle consigne client pour les cartes qui étaient « alimentées par le
        chariot » : on GARDE la couleur du flux (matching/ES/garantie/usinage…)
        mais on met le NOM DU CLIENT en principal + le NUMÉRO DE DOSSIER moteur
        (si présent) + le NUMÉRO D'OF.

        Le contrat de clés est conservé pour ne pas casser les templates :
          - chariot_color : couleur HEX dérivée du TYPE DE PROCESS du dossier
            (type_OF, charte engine.report.color éditable par le client) ;
          - chariot_type  : type_OF du dossier (sert au badge / classe CSS) ;
          - chariot_name  : NOM DU CLIENT (affiché en principal sur la carte) ;
          - of_name       : numéro de l'OF carrier actif du dossier (si présent).
        """
        result = {
            "chariot_name": "",
            "chariot_color": "",
            "chariot_type": "",
            "of_name": "",
        }
        if not dossier:
            return result
        # Couleur = type de process (flux) via la charte éditable client. Reste
        # distincte par flux (MATCHING orange / ES gris / USINAGE vert /
        # GARANTIE bleu). type_OF est déjà la clé MAJUSCULE attendue par
        # _hex_for_type → on l'utilise directement (pas la voie chariot_type).
        result["chariot_type"] = dossier.type_OF or ""
        result["chariot_color"] = self.env["engine.report.color"]._hex_for_type(
            dossier.type_OF, dossier.company_id,
        )
        # Principal = nom du client.
        result["chariot_name"] = (
            dossier.partner_id.display_name if dossier.partner_id else ""
        ) or ""
        # Numéro d'OF = OF carrier actif du dossier (non annulé / non terminé).
        # v19.0.38.256.0 — via _engine_carrier_ofs : production_ids est trié
        # id desc, un [:1] brut affichait le DERNIER sous-OF rectif créé
        # (ex. carte Sablage → REF du sous-OF vilo au lieu du carrier).
        carriers = dossier._engine_carrier_ofs()
        active_of = carriers.filtered(
            lambda p: p.state not in ("cancel", "done")
        )[:1] or carriers[:1]
        result["of_name"] = active_of.name or "" if active_of else ""
        return result

    @api.model
    def _serialize_rectif_workorder(self, wo):
        """v19.0.31.0.2 (2026-05-21) — Phase D refonte rectif. Format
        standard d'un mrp.workorder Rectif (is_rectif_workorder=True) pour
        les cards dashboard Usinage. Ex _serialize_rectif_operation qui
        prenait un engine.rectif.operation (modèle dropé en Phase E).

        Le contrat data exposé (clés du payload) est conservé pour ne pas
        casser le frontend (sub_usinage.xml + sub_usinage.js) : id =
        wo.id, workorder_id = wo.id (self-ref pour rétrocompat), name =
        wo.display_name, kit_product_* = engine_rectif_product_id, etc.
        """
        wo_payload = self._serialize_workorder(wo) if wo else {}
        # Liste compacte des lots à rectifier — pour preview hover/clic.
        repair_lots = []
        for lot in wo.repair_lot_ids:
            repair_lots.append({
                "id": lot.id,
                "name": lot.name or "",
                "product_name": lot.product_id.display_name or "",
                "repair_state": getattr(lot, "repair_state", "") or "",
            })
        dossier = wo.refurbish_order_id.dossier_id if wo.refurbish_order_id else False
        # Session CQ active : sur le WO natif, accès via O2M
        # engine_control_session_ids[:1].
        sessions = getattr(wo, "engine_control_session_ids", False)
        session = sessions[:1] if sessions else False
        # v19.0.38.142.0 (2026-06-08) — POST-DROP MRP : `wo.engine_rectif_mode`
        # n'existe plus sur engine.refurbish.operation (champ mrp) → AttributeError
        # qui crashait tout le payload Rectification (« Données indisponibles »)
        # dès qu'une rectif remontait. Le mode rectif vit maintenant sur
        # `subassembly` (bloc/culasse/vilebrequin, dérivé du kit) et le kit sur
        # `kit_product_id` (l'ancien code les figeait à False faute du champ —
        # il existe désormais, on les renseigne vraiment).
        kit = wo.kit_product_id
        # v19.0.38.169.x (Lot E — visibilité hiérarchie sous-OF, audit go-live) —
        # La rectif culasse/bloc/vilo vit désormais dans un SOUS-OF
        # (engine.refurbish.order enfant, parent_refurbish_order_id posé au Go).
        # Le rectifieur doit SAVOIR à quel moteur (OF carrier parent + client)
        # appartient la pièce qu'il rectifie, pour ne pas la mélanger avec une
        # autre culasse. On expose ici, de façon défensive (False/0/"" si pas de
        # hiérarchie), les liens parent↔enfant de l'OF de cette opération.
        of = wo.refurbish_order_id
        parent_of = of.parent_refurbish_order_id if of else False
        is_suboff = bool(parent_of)
        parent_dossier = parent_of.dossier_id if parent_of else False
        # Enfants non-annulés (un OF carrier a N sous-OF de rectification).
        if of:
            child_offs = of.child_refurbish_order_ids.filtered(
                lambda c: c.state != "cancel"
            )
        else:
            child_offs = self.env["engine.refurbish.order"].browse()
        return {
            "id": wo.id,
            "name": wo.display_name or wo.name or "",
            "workorder_id": wo.id,
            "refurbish_order_id": wo.refurbish_order_id.id if wo.refurbish_order_id else False,
            "production_name": wo.refurbish_order_id.name if wo.refurbish_order_id else "",
            "workcenter_id": wo.workcenter_id.id if wo.workcenter_id else False,
            "workcenter_name": wo.workcenter_id.name if wo.workcenter_id else "",
            "state": wo.state or "",
            "rectif_mode": wo.subassembly or "",
            "kit_product_id": kit.id if kit else False,
            "kit_product_name": kit.display_name if kit else "",
            "repair_lot_count": wo.repair_lot_count,
            "is_empty": wo.is_kit_empty,
            "repair_lots": repair_lots,
            "dossier_id": dossier.id if dossier else False,
            "dossier_ref": dossier.ref if dossier else "",
            "dossier_name": dossier.name if dossier else "",
            "date_start": fields.Datetime.to_string(wo.date_start) if wo.date_start else "",
            "date_start_fmt": (
                wo.date_start.strftime("%d/%m %H:%M") if wo.date_start else ""
            ),
            "date_finished": fields.Datetime.to_string(wo.date_finished) if wo.date_finished else "",
            "date_finished_fmt": (
                wo.date_finished.strftime("%d/%m %H:%M") if wo.date_finished else ""
            ),
            "user_id": wo_payload.get("user_id", False),
            "user_name": wo_payload.get("user_name", ""),
            "go_status": wo_payload.get("go_status", "pending"),
            "scheduling_state": wo_payload.get("scheduling_state", ""),
            # v19.0.39.x — flux propagé (bordure gauche de flux carte rectif).
            "flow": wo_payload.get("flow", ""),
            "session_id": session.id if session else False,
            # v19.0.33.0.122 (Augustin 2026-05-25) — propage les fields
            # enrichis card (partner_name + chariot_*) au sub-dashboard
            # Rectification, qui utilisait son propre payload sans ces clés.
            "partner_name": wo_payload.get("partner_name", ""),
            # v19.0.38.158.0 (Lot 2 drop chariots) — chariot_* ne portent plus
            # un chariot : chariot_name = nom client, chariot_color = couleur du
            # flux (type_OF), chariot_type = type_OF. of_name = n° OF carrier.
            "chariot_name": wo_payload.get("chariot_name", ""),
            "chariot_color": wo_payload.get("chariot_color", ""),
            "chariot_type": wo_payload.get("chariot_type", ""),
            "of_name": wo_payload.get("of_name", ""),
            # v19.0.33.0.142 — propage motor_model + wo_status pour Rectif.
            "motor_model_name": wo_payload.get("motor_model_name", ""),
            "wo_status_label": wo_payload.get("wo_status_label", ""),
            "wo_status_color": wo_payload.get("wo_status_color", ""),
            # v19.0.33.0.161 (Augustin 2026-05-26) — propage les 2 badges
            # orthogonaux (bloqué + timing) pour la card refondue Rectification.
            "wo_block_label": wo_payload.get("wo_block_label", ""),
            "wo_block_color": wo_payload.get("wo_block_color", ""),
            # v19.0.38.194.0 (Inc M) — raison de blocage (texte) + badge statut
            # métier (l'audit a relevé que ce serializer ne les propageait pas).
            "wo_block_reason": wo_payload.get("wo_block_reason", ""),
            "engine_statut_label": wo_payload.get("engine_statut_label", ""),
            "engine_statut_tone": wo_payload.get("engine_statut_tone", ""),
            "wo_timing_label": wo_payload.get("wo_timing_label", ""),
            "wo_timing_color": wo_payload.get("wo_timing_color", ""),
            # v19.0.38.169.x (Lot E — hiérarchie sous-OF) — relation parent↔enfant
            # de l'OF de cette opération rectif, pour que le rectifieur identifie
            # à quel moteur (et client) appartient la pièce qu'il rectifie.
            "is_suboff": is_suboff,
            "parent_of_name": parent_of.name if parent_of else "",
            "parent_dossier_ref": (
                (parent_dossier.ref or parent_dossier.name) if parent_dossier else ""
            ),
            "parent_partner_name": (
                parent_dossier.partner_id.name
                if (parent_dossier and parent_dossier.partner_id) else ""
            ),
            "parent_of_id": parent_of.id if parent_of else False,
            # Vu côté OF carrier (pas un sous-OF) : combien de sous-OF rectif
            # actifs il pilote, et leurs noms (repérage rapide).
            "child_suboff_count": len(child_offs),
            "child_suboff_names": child_offs.mapped("name"),
        }

    # ----------------------------------------------------------------
    # Sous-dashboard Demontage / Metrologie / Sablage / CQ
    # ----------------------------------------------------------------
    @api.model
    def _get_demontage_payload(self, filters):
        """Atelier amont : demontage, metrologie, sablage, CQ post-demontage."""
        from datetime import timedelta
        Workorder = self.env["engine.refurbish.operation"]
        Workcenter = self.env["engine.workcenter"]

        f = filters or {}
        # v19.0.38.143.0 (Augustin 2026-06-08) — vue simplifiée SANS filtres : on
        # arrive directement sur les postes avec TOUTES les opérations actives
        # (en attente / planifiées / en cours), chacune avec son badge de statut.
        wf = f.get("filter") or "all"
        of_filter_id = f.get("of_id")
        date_range = f.get("date_range")
        dt_from, dt_to = self._resolve_date_range(date_range)

        # v19.0.29.0.22 (2026-05-19) — refonte sémantique sous-dashboard Démontage.
        # Décision Augustin : chaque filtre porte SES propres règles (WC affichés,
        # state WO, state dossier).
        #
        # | filtre            | WC affichés     | state WO            | state dossier              |
        # |-------------------|-----------------|---------------------|----------------------------|
        # | planifie          | Valo + Sablage  | ready (à faire)     | aucun (peu importe stage)  |
        # | diag_en_cours     | Valo seul       | progress            | aucun                      |
        # | sablage_en_cours  | Sablage seul    | progress            | aucun                      |
        # | a_livrer          | Valo + Sablage  | done                | cq_valorisation/attente_cl |
        #
        # v19.0.38.142.0 (Augustin 2026-06-08) — « Planifié » = les WO À FAIRE
        # (state `ready`) de chaque poste, SANS exiger de date_start. Avant :
        # state ∈ [ready, blocked] ET date_start posée → un WO devenu `ready`
        # après l'accord client (ex. Sablage débloqué) mais non encore daté
        # était INVISIBLE (date_start vide), et les WO `blocked` (en attente DAG,
        # ex. Sablage AVANT accord) polluaient la colonne. Désormais : avant
        # accord on ne voit que le Démontage (ready) ; après accord le Sablage
        # (ready) apparaît. Le bucket reste celui du poste du WO.
        # "À livrer" = dossiers ayant terminé valo+sablage (state dossier post-).
        # Anciens chips (all/demo/sand) gardés en alias pour compat localStorage.
        wc_codes_by_filter = {
            "planifie":         ["demo", "sand"],
            "diag_en_cours":    ["demo"],
            "sablage_en_cours": ["sand"],
            "a_livrer":         ["demo", "sand"],
            # Alias rétrocompat localStorage
            "all":  ["demo", "sand"],
            "demo": ["demo"],
            "sand": ["sand"],
        }
        wo_states_by_filter = {
            # Vue simplifiée par défaut : toutes les ops actives d'un poste.
            "all":              ["blocked", "ready", "progress"],
            "planifie":         ["ready"],
            "diag_en_cours":    ["progress"],
            "sablage_en_cours": ["progress"],
            "a_livrer":         ["done"],
        }
        dossier_states_by_filter = {
            "a_livrer": ["cq_valorisation", "attente_client"],
        }
        wc_codes = wc_codes_by_filter.get(wf, ["demo", "sand"])
        wc_ids = self._resolve_workcenter_ids(wc_codes)
        wo_target_states = wo_states_by_filter.get(wf)
        dossier_target_states = dossier_states_by_filter.get(wf)

        # Domaine : on bypass _dashboard_operator_visible_wo_domain (qui force
        # state in [ready, progress]) car ce filtre porte ses propres states.
        # En revanche on conserve date_start + employee_assigned_ids posés
        # (sémantique "planifié individuellement" Augustin 2026-05-04), sauf
        # pour "a_livrer" qui regarde des WO done.
        # v19.0.29.0.35 (2026-05-19) — fix UX "Planifié" : drop la contrainte
        # MO.scheduling_state=planned/running pour ce filtre. Un WO avec une
        # date_start posée est "planifié" même si la MO globale reste en
        # scheduling_state=to_plan (workflow réel : la MO conserve to_plan
        # tant que tous ses WO ne sont pas dispatchés). Pour les filtres
        # "en cours" / "à livrer", on conserve _dashboard_active_mo_domain
        # car la MO doit être effectivement active.
        domain = ["|", ("refurbish_order_id.lot_id", "!=", False),
                  ("refurbish_order_id.workflow_type", "=", "magasin_batch")]
        if wf == "planifie":
            domain.append(
                ("refurbish_order_id.state", "in", ["confirmed", "in_progress"])
            )
        else:
            domain += self._dashboard_active_mo_domain()
        if wo_target_states:
            domain.append(("state", "in", wo_target_states))
        # v19.0.38.142.0 (Augustin 2026-06-08) — « Planifié » n'exige PLUS de
        # date_start : un WO `ready` (à faire) doit apparaître dans la colonne de
        # son poste dès qu'il est actionnable (ex. Sablage débloqué à l'accord
        # client), même si personne ne lui a encore posé de date au Gantt. Avant,
        # l'exigence date_start le rendait invisible. Les filtres « en cours »
        # (diag/sablage) gardent l'exigence date_start (un WO démarré est daté).
        if wf not in ("a_livrer", "planifie", "all"):
            domain.append(("date_start", "!=", False))
        if wc_ids:
            domain.append(("workcenter_id", "in", wc_ids))
        if dossier_target_states:
            domain.append(("refurbish_order_id.dossier_id.state", "in", dossier_target_states))

        if of_filter_id:
            domain.append(("refurbish_order_id", "=", of_filter_id))
        # Augustin 2026-05-03 (S7) : filtre période sur date_start
        if dt_from:
            domain.append(("date_start", ">=", fields.Datetime.to_string(dt_from)))
        if dt_to:
            domain.append(("date_start", "<=", fields.Datetime.to_string(dt_to)))
        wos = Workorder.search(domain, order="workcenter_id, date_start asc")
        workcenters = Workcenter.browse(wc_ids) if wc_ids else Workcenter.browse(wos.mapped("workcenter_id").ids)

        # Bucketisation par workcenter
        buckets = {}
        for wc in workcenters:
            buckets[wc.id] = {
                "id": wc.id,
                "name": wc.name,
                "code": self._DASHBOARD_WC_CODE_TO_LOGICAL.get(wc.code, ""),
                "workorders": [],
                "queue_count": 0,
                "in_progress_count": 0,
                "charge_color": "neutral",
            }
        for wo in wos:
            wc_id = wo.workcenter_id.id
            if wc_id not in buckets:
                continue
            buckets[wc_id]["workorders"].append(self._serialize_workorder(wo))
            if wo.state == "ready":
                buckets[wc_id]["queue_count"] += 1
            elif wo.state == "progress":
                buckets[wc_id]["in_progress_count"] += 1

        # v19.0.33.0.155 (Augustin 2026-05-26) — tri priorité opérateur :
        # En retard (danger) > En cours (warning) > À faire (info) > Planifié.
        # À priorité égale, tri par date_start ascendant (plus urgent en
        # tête). Le but : l'opérateur voit immédiatement par où commencer
        # sans avoir à lire les badges un par un.
        color_priority = {"danger": 0, "warning": 1, "info": 2, "secondary": 3}
        for b in buckets.values():
            b["workorders"].sort(key=lambda w: (
                color_priority.get(w.get("wo_status_color") or "", 9),
                w.get("date_start") or "9999-12-31",
            ))

        # Couleur de charge selon volume (seuils parametrables Augustin 2026-05-03)
        wc_warn = self.env.company.engine_dashboard_wc_load_warning or 4
        wc_danger = self.env.company.engine_dashboard_wc_load_danger or 8
        for b in buckets.values():
            total = b["queue_count"] + b["in_progress_count"]
            if total >= wc_danger:
                b["charge_color"] = "danger"
            elif total >= wc_warn:
                b["charge_color"] = "warning"
            elif total > 0:
                b["charge_color"] = "good"

        # WO bloques > N heures (seuil parametrable)
        blocked_hours = self.env.company.engine_dashboard_blocked_alert_hours or 24
        cutoff = fields.Datetime.now() - timedelta(hours=blocked_hours)
        blocked_domain = [
            ("state", "=", "blocked"),
            ("write_date", "<=", cutoff),
            "|", ("refurbish_order_id.lot_id", "!=", False),
            ("refurbish_order_id.workflow_type", "=", "magasin_batch"),
        ] + self._dashboard_active_mo_domain()
        if wc_ids:
            blocked_domain.append(("workcenter_id", "in", wc_ids))
        blocked_wos = Workorder.search(blocked_domain, limit=20)
        blocked_serialized = []
        now = fields.Datetime.now()
        for wo in blocked_wos:
            since_h = int((now - wo.write_date).total_seconds() // 3600) if wo.write_date else 0
            entry = self._serialize_workorder(wo)
            entry["blocked_since"] = "%dh" % since_h
            blocked_serialized.append(entry)

        # KPIs
        week_start = fields.Date.today() - timedelta(days=fields.Date.today().weekday())
        wo_done_week = Workorder.search_count([
            ("state", "=", "done"),
            ("date_finished", ">=", str(week_start)),
            ("workcenter_id", "in", wc_ids),
        ]) if wc_ids else 0

        # 14.74 : planning adaptatif selon date_range (jour/semaine/mois)
        # via _resolve_planning_window. Auparavant : 7 jours hardcodes.
        anchor_offset = int(f.get("planning_offset") or 0)
        view_mode = f.get("planning_view") or "day"
        window = self._resolve_planning_window(date_range, anchor_offset, view_mode)
        planning_domain = [
            ("state", "in", self._dashboard_operator_wo_states()),
            ("date_start", ">=", window["start_date"]),
            ("date_start", "<=", window["end_date"] + " 23:59:59"),
        ] + self._dashboard_active_mo_domain()
        if wc_ids:
            planning_domain.append(("workcenter_id", "in", wc_ids))
        planning_wos = Workorder.search(planning_domain, order="date_start asc")
        planning_days = self._build_planning_buckets(window, planning_wos)
        planning_meta = {
            "mode": window["mode"],
            "start_date": window["start_date"],
            "end_date": window["end_date"],
            "anchor_offset": anchor_offset,
            "has_prev": window.get("has_prev", False),
            "has_next": window.get("has_next", False),
            "total": window.get("total", len(window["buckets"])),
        }

        # Annotation pastilles element-level (Augustin 2026-05-03)
        for b in buckets.values():
            self._annotate_unread(b.get("workorders") or [], "engine.refurbish.operation")
        self._annotate_unread(blocked_serialized, "engine.refurbish.operation")
        for day in planning_days:
            self._annotate_unread(day.get("workorders") or [], "engine.refurbish.operation")

        return {
            "kpis": {
                "wo_en_cours":     sum(b["in_progress_count"] for b in buckets.values()),
                "wo_a_faire":      sum(b["queue_count"] for b in buckets.values()),
                "wo_blocked_24h":  len(blocked_serialized),
                "wo_done_week":    wo_done_week,
            },
            "workcenters": list(buckets.values()),
            "blocked_24h": blocked_serialized,
            "planning_days": planning_days,
            "planning_meta": planning_meta,
        }

    # ----------------------------------------------------------------
    # Sous-dashboard Usinage (operations + planning)
    # ----------------------------------------------------------------
    @api.model
    def _get_usinage_payload(self, filters):
        """Workorders usinage filtrables par état dossier (Planifié/En cours/À livrer).

        v3.11.13 (2026-05-09) : ajout filtre `view` ∈ {planifie, en_cours,
        a_livrer} aligné brief client. Mapping :
          - planifie : dossier en `magasin`/`magasin_reception_validee`
          - en_cours : dossier en `rectification`
          - a_livrer : dossier en `prep_assemblage`
        """
        from datetime import timedelta
        Workorder = self.env["engine.refurbish.operation"]
        Lot = self.env["stock.lot"]

        f = filters or {}
        of_filter_id = f.get("of_id")
        dt_from, dt_to = self._resolve_date_range(f.get("date_range"))
        # v19.0.38.143.0 — vue simplifiée sans filtres : toutes les rectifs actives.
        view = f.get("view") or "all"

        # v19.0.29.0.24 (2026-05-19) : refonte filtre Usinage alignée Démontage.
        # - planifie : WO state ready/blocked, date_start posée, peu importe stage
        # - en_cours : WO state progress, opérateur assigné requis
        # - a_livrer : dossier state=prep_assemblage (logique inchangée)
        wc_ids = self._resolve_workcenter_ids(["usin"])
        # v19.0.38.142.0 (Augustin 2026-06-08) — MÊME correctif que Démontage :
        # « Planifié » = les rectifs À FAIRE (state `ready`) SANS exiger de
        # date_start. Avant : [ready, blocked] + date_start posée → une rectif
        # devenue `ready` (sablage terminé) mais non datée restait INVISIBLE,
        # alors que son créneau planning existe. Les rectifs `blocked` (en
        # attente de la précédente, routing séquentiel) n'apparaissent que
        # lorsqu'elles deviennent actionnables.
        wo_states_by_view = {
            "all":      ["blocked", "ready", "progress"],
            "planifie": ["ready"],
            "en_cours": ["progress"],
            "a_livrer": ["done"],
        }
        wo_target_states = wo_states_by_view.get(view)
        domain = ["|", ("refurbish_order_id.lot_id", "!=", False),
                  ("refurbish_order_id.workflow_type", "=", "magasin_batch")]
        if view == "planifie":
            domain.append(
                ("refurbish_order_id.state", "in", ["confirmed", "in_progress"])
            )
        else:
            domain += self._dashboard_active_mo_domain()
        if wo_target_states:
            domain.append(("state", "in", wo_target_states))
        if view not in ("a_livrer", "planifie", "all"):
            domain.append(("date_start", "!=", False))
        if wc_ids:
            domain.append(("workcenter_id", "in", wc_ids))
        if of_filter_id:
            domain.append(("refurbish_order_id", "=", of_filter_id))
        if dt_from:
            domain.append(("date_start", ">=", fields.Datetime.to_string(dt_from)))
        if dt_to:
            domain.append(("date_start", "<=", fields.Datetime.to_string(dt_to)))

        # Stage métier dossier conservé uniquement pour "a_livrer" (sortie atelier).
        stage_to_states = {
            "a_livrer": ["prep_assemblage"],
        }
        target_states = stage_to_states.get(view)
        if target_states:
            domain.append(("refurbish_order_id.dossier_id.state", "in", target_states))

        wos = Workorder.search(domain, order="sequence, date_start asc")

        # v19.0.38.24.0 (drop mrp) — Regroupement par étape : clé = nom de
        # l'opération (copié de engine.bom.operation.name → distinct par étape de
        # routing, partagé entre OF). Remplace l'ancien wo.operation_id (lien
        # routing mrp) ; l'opération est désormais l'unité elle-même.
        ops_map = {}
        for wo in wos:
            key = wo.name or "Sans opération"
            if key not in ops_map:
                ops_map[key] = {
                    "code": key,
                    "name": key,
                    "workorders": [],
                }
            ops_map[key]["workorders"].append(self._serialize_workorder(wo))

        # 14.74 : planning adaptatif selon date_range (jour/semaine/mois)
        anchor_offset = int(f.get("planning_offset") or 0)
        view_mode_u = f.get("planning_view") or "day"
        date_range_u = f.get("date_range")
        window_u = self._resolve_planning_window(date_range_u, anchor_offset, view_mode_u)
        days = self._build_planning_buckets(window_u, wos)
        planning_meta = {
            "mode": window_u["mode"],
            "start_date": window_u["start_date"],
            "end_date": window_u["end_date"],
            "anchor_offset": anchor_offset,
            "has_prev": window_u.get("has_prev", False),
            "has_next": window_u.get("has_next", False),
            "total": window_u.get("total", len(window_u["buckets"])),
        }

        # Augustin 2026-05-03 (S1) : pieces en usinage = lots avec
        # repair_state in (to_repair, in_repair). Le state distingue :
        #  - to_repair = pas encore parti chez le prestataire
        #  - in_repair = actuellement en usinage chez le prestataire
        # Le badge UI affiche "À envoyer" vs "En usinage".
        pieces = []
        if "repair_state" in Lot._fields:
            in_repair = Lot.search([
                ("repair_state", "in", ["in_repair", "to_repair"]),
            ], limit=30)
            for lot in in_repair:
                # Lookup picking interne en cours pour le lot (vers location
                # rectification) -> recupere expected_return + rectifier
                rectifier_name = ""
                # v19.0.38.171.0 — rectif_expected_return_date vivait sur le chariot
                # (stock.package, droppé) ; pas de date de retour rectif côté lot.
                expected_return = ""
                pieces.append({
                    "id": lot.id,
                    "name": "%s — %s" % (lot.product_id.display_name or "", lot.name or ""),
                    "product_name": lot.product_id.display_name or "",
                    "repair_state": lot.repair_state or "",
                    "rectifier_name": rectifier_name,
                    "expected_return": expected_return,
                })

        week_start = fields.Date.today() - timedelta(days=fields.Date.today().weekday())
        ops_done_week = Workorder.search_count([
            ("state", "=", "done"),
            ("date_finished", ">=", str(week_start)),
            ("workcenter_id", "in", wc_ids),
        ]) if wc_ids else 0

        # Annotation pastilles element-level (Augustin 2026-05-03)
        for op in ops_map.values():
            self._annotate_unread(op.get("workorders") or [], "engine.refurbish.operation")
        for day in days:
            self._annotate_unread(day.get("workorders") or [], "engine.refurbish.operation")
        self._annotate_unread(pieces, "stock.lot")

        # Augustin 2026-05-03 : matrice operation × jour pour vue planning
        # unifie. Chaque ligne = une operation, chaque colonne = un jour.
        # Permet une lecture par TYPE d'operation (Surfacage / Alesage /
        # Chemisage / etc.).
        # v19.0.29.0.75 : fix NameError 'today' / 'days_fr' jamais définis
        # dans le scope. Init local pour matrix operation × jour.
        today = fields.Date.today()
        days_fr = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"]
        operation_matrix = []
        op_keys = sorted(ops_map.keys(), key=lambda k: ops_map[k]["name"])
        for op_key in op_keys:
            op_meta = ops_map[op_key]
            op_wos = wos.filtered(lambda w: (w.name or "Sans opération") == op_key)
            row_days = []
            for d in range(7):
                day = today + timedelta(days=d)
                day_wos = op_wos.filtered(
                    lambda w: w.date_start and w.date_start.date() == day
                )
                row_days.append({
                    "date": str(day),
                    "label": days_fr[day.weekday()],
                    "workorders": [self._serialize_workorder(w) for w in day_wos],
                })
            for d in row_days:
                self._annotate_unread(d.get("workorders") or [], "engine.refurbish.operation")
            operation_matrix.append({
                "operation_name": op_meta["name"],
                "operation_code": op_meta["code"],
                "days": row_days,
                "total_count": sum(len(d["workorders"]) for d in row_days),
            })

        # v19.0.29.0.76 (2026-05-20) : buckets par workcenter (Bloc /
        # Culasse / Vilebrequin) pour reproduire la structure du sub-
        # dashboard Valorisation. Chaque carte WC affiche ses WO actifs.
        # v19.0.30.0.6 (2026-05-21) : entité métier = engine.rectif.operation
        # avec WO natif embed pour fallback.
        # v19.0.31.0.2 (2026-05-21) : Phase D refonte rectif — drop de
        # l'indirection rectif.operation. Les cards listent directement
        # les mrp.workorder filtrés is_rectif_workorder=True. La clé
        # operations[] conserve la même structure payload (cf
        # _serialize_rectif_workorder) pour ne pas casser le frontend.
        # workorders[] reste vide (rétrocompat front, plus de fallback
        # nécessaire — l'identité op=wo est désormais 1:1).
        Workcenter = self.env["engine.workcenter"]
        wc_recs = Workcenter.browse(wc_ids) if wc_ids else Workcenter
        wc_buckets = {}
        for wc in wc_recs:
            wc_buckets[wc.id] = {
                "id": wc.id,
                "name": wc.name,
                "operations": [],
                "workorders": [],
                "queue_count": 0,
                "in_progress_count": 0,
                "charge_color": "neutral",
            }
        # Itère directement sur les WO Rectif (wos déjà filtrés en amont
        # sur is_rectif_workorder=True via le domain principal). Chaque
        # WO produit une card "operation" dans son workcenter bucket.
        for wo in wos:
            bucket = wc_buckets.get(wo.workcenter_id.id)
            if not bucket:
                continue
            bucket["operations"].append(self._serialize_rectif_workorder(wo))
            st = wo.state
            if st in ("ready", "blocked"):
                bucket["queue_count"] += 1
            elif st == "progress":
                bucket["in_progress_count"] += 1
        wc_warn = self.env.company.engine_dashboard_wc_load_warning or 4
        wc_danger = self.env.company.engine_dashboard_wc_load_danger or 8
        for b in wc_buckets.values():
            total = b["queue_count"] + b["in_progress_count"]
            if total >= wc_danger:
                b["charge_color"] = "danger"
            elif total >= wc_warn:
                b["charge_color"] = "warning"
            elif total > 0:
                b["charge_color"] = "good"
            # v19.0.31.0.2 (2026-05-21) : Phase D refonte rectif —
            # operations[] = WO directs, workorder_id = wo.id (self-ref).
            # workorders[] reste exposé vide pour rétrocompat frontend.
            self._annotate_unread(
                b.get("operations") or [], "engine.refurbish.operation", id_key="workorder_id",
            )

        return {
            "kpis": {
                "ops_a_faire":   sum(1 for w in wos if w.state == "ready"),
                "ops_en_cours":  sum(1 for w in wos if w.state == "progress"),
                "pieces_rectif": len(pieces),
                "ops_done_week": ops_done_week,
            },
            "operations": list(ops_map.values()),
            "workcenters": list(wc_buckets.values()),
            "planning_days": days,
            "planning_meta": planning_meta,
            "operation_matrix": operation_matrix,
            "pieces": pieces,
        }

    # ----------------------------------------------------------------
    # Sous-dashboard Assemblage (OF a assembler + en cours)
    # ----------------------------------------------------------------
    @api.model
    def _get_assemblage_payload(self, filters):
        """OF planifies par le magasin + en cours d'assemblage + planning."""
        from datetime import timedelta
        Dossier = self.env["engine.dossier"]
        Workorder = self.env["engine.refurbish.operation"]

        f = filters or {}
        # v19.0.38.143.0 — vue simplifiée : dossiers en fabrication (prép /
        # assemblage / CQ final) sans filtres.
        wf = f.get("filter") or "all"
        of_filter_id = f.get("of_id")
        dt_from, dt_to = self._resolve_date_range(f.get("date_range"))

        # v3.11.13 (2026-05-09) : refonte chips Fabrication alignée brief
        # client (Planifié / En cours / À livrer). Backwards-compat avec les
        # anciens chips conservé via les alias.
        # v19.0.33.0.124 (Augustin 2026-05-25) : "Planifié" inclut désormais
        # les dossiers en amont (demontage/sablage/rectification) dès qu'un
        # WO Fab est planifié (date_start posée). Avant : visible seulement
        # quand dossier=prep_assemblage, ce qui rendait le WO Fab invisible
        # tant que magasin n'avait pas fini de préparer le chariot.
        state_filter = {
            # Vue simplifiée : dossiers réellement au stade fabrication.
            "all":         ["prep_assemblage", "assemblage", "cq_final"],
            "planifie":    [
                "demontage_planifie", "demontage", "controle_valorisation",
                "cq_demontage", "cq_valorisation", "attente_client",
                "sablage", "magasin", "magasin_reception_validee",
                "rectification", "prep_assemblage",
            ],
            "en_cours":    ["assemblage", "cq_final"],
            "a_livrer":    ["pret_livrer"],
            # Alias historiques (a_assembler / cq_final / tous) pour ne pas
            # casser un éventuel localStorage non purgé.
            "a_assembler": ["prep_assemblage"],
            "cq_final":    ["cq_final"],
            "tous":        ["prep_assemblage", "assemblage", "cq_final", "pret_livrer"],
        }
        states = state_filter.get(wf, state_filter["planifie"])

        dossier_domain = [("state", "in", states), ("active", "=", True)]
        # v19.0.33.0.124 : si filtre "planifie", restreint aux dossiers
        # qui ont au moins un WO Fabrication (workcenter MONT) avec
        # date_start posée et state in (blocked, ready). Évite de polluer
        # avec des dossiers en demontage sans planif Fab.
        if wf == "planifie":
            mont_wc_ids_planifie = self._resolve_workcenter_ids(["mont"])
            if mont_wc_ids_planifie:
                Workorder = self.env["engine.refurbish.operation"]
                # v19.0.38.142.0 (Augustin 2026-06-08) — exigence date_start
                # RETIRÉE (même bug que Démontage/Rectif) : un WO Fabrication
                # ready/blocked mais non daté ne doit pas faire disparaître son
                # dossier de l'onglet Fabrication. Le créneau planning existe.
                wo_fab_planifie = Workorder.search([
                    ("workcenter_id", "in", mont_wc_ids_planifie),
                    ("state", "in", ["blocked", "ready"]),
                    ("refurbish_order_id.dossier_id", "!=", False),
                ])
                dossier_ids_fab = wo_fab_planifie.mapped(
                    "refurbish_order_id.dossier_id.id"
                )
                if dossier_ids_fab:
                    dossier_domain.append(("id", "in", dossier_ids_fab))
                else:
                    dossier_domain.append(("id", "=", 0))  # rien
        # Si filtre OF actif, restreint au dossier de cet OF
        if of_filter_id:
            production = self.env["engine.refurbish.order"].browse(of_filter_id)
            if production.exists() and production.dossier_id:
                dossier_domain.append(("id", "=", production.dossier_id.id))
            else:
                # OF sans dossier : aucun résultat
                dossier_domain.append(("id", "=", 0))
        # Augustin 2026-05-03 (S7) : filtre période sur delai_deadline
        if dt_from:
            dossier_domain.append(("delai_deadline", ">=", fields.Datetime.to_string(dt_from)))
        if dt_to:
            dossier_domain.append(("delai_deadline", "<=", fields.Datetime.to_string(dt_to)))

        dossiers = Dossier.search(
            dossier_domain,
            order="delai_deadline asc",
            limit=50,
        )

        # v3.24-g (2026-05-15) : qual_wc_ids supprimé (workcenter QUAL droppé).
        # Le CQ Final est désormais sur le WC Fabrication (mont).
        mont_wc_ids = self._resolve_workcenter_ids(["mont"])

        state_label_map = {
            "prep_assemblage": "Préparation",
            "assemblage":      "En assemblage",
            "cq_final":        "CQ final",
            "pret_livrer":     "Prêt à livrer",
        }
        state_color_map = {
            "prep_assemblage": "info",
            "assemblage":      "warning",
            "cq_final":        "primary",
            "pret_livrer":     "success",
        }
        # v19.0.39.x (Augustin 2026-06-10) — colonne fab UNIQUE : tous les OF
        # (clients + réassort magasin) dans la même liste, distingués par une
        # ÉTIQUETTE DE FLUX. Libellé court + ton de badge par workflow_type.
        flow_badge_map = {
            "matching":      {"label": "Matching",      "tone": "primary"},
            "garantie":      {"label": "Garantie",      "tone": "danger"},
            "es":            {"label": "Échange std",   "tone": "info"},
            "usinage":       {"label": "Usinage",       "tone": "secondary"},
            "magasin_batch": {"label": "Fab. magasin",  "tone": "warning"},
        }

        dossiers_data = []
        for d in dossiers:
            # v19.0.33.0.126 (Augustin 2026-05-25) : expose la MO active
            # (production_id) pour que le clic sur la card ouvre l'OF
            # directement au lieu du dossier moteur.
            # v19.0.38.256.0 — carrier seulement (O2M id desc → [:1] brut
            # ramenait un sous-OF rectif, faussant child_offs_fab + le clic).
            active_prod = d._engine_carrier_ofs().filtered(
                lambda p: p.state not in ("cancel", "done")
            )[:1]
            # v19.0.38.169.x (Lot E — hiérarchie sous-OF) — le monteur consomme
            # les sous-ensembles (culasse/bloc/vilo) rectifiés dans des SOUS-OF
            # enfants de l'OF carrier. On expose ici, sur la card dossier, le nb
            # de sous-OF rectif actifs + leurs noms, pour que le monteur sache de
            # combien de pièces dépend l'assemblage et d'où elles viennent.
            # active_prod est l'OF carrier (parent) de ce dossier.
            child_offs_fab = active_prod.child_refurbish_order_ids.filtered(
                lambda c: c.state != "cancel"
            ) if active_prod else self.env["engine.refurbish.order"].browse()
            entry = {
                "id": d.id,
                "name": d.name,
                "dossier_ref": d.ref or "",
                # v19.0.38.169.x — sous-OF rectif pilotés par l'OF carrier.
                "child_suboff_count": len(child_offs_fab),
                "child_suboff_names": child_offs_fab.mapped("name"),
                "state": d.state,
                "state_label": state_label_map.get(d.state, d.state),
                "state_color": state_color_map.get(d.state, "secondary"),
                "partner_name": d.partner_id.name if d.partner_id else "",
                "motor_ref": d.lot_id.name if d.lot_id else "",
                # v19.0.38.173.0 — modèle moteur (hero de la carte fab, comme diag).
                "motor_model_name": self._get_motor_model_name(d),
                "delai_status": d.delai_status if "delai_status" in d._fields else None,
                "delai_label": "%s j restants" % d.delai_jours_restants if (
                    "delai_jours_restants" in d._fields and d.delai_jours_restants is not None
                ) else "",
                "workorder": None,
                "production_id": active_prod.id if active_prod else False,
                "production_name": active_prod.name if active_prod else "",
                # v19.0.39.x — étiquette de flux (Matching / Garantie / Échange
                # std…) lue sur l'OF carrier. Permet la colonne fab unifiée.
                "flow_badge": flow_badge_map.get(
                    active_prod.workflow_type if active_prod else False,
                    {"label": "", "tone": "secondary"},
                ),
                # v19.0.39.x — code flux (bordure gauche carte). Lu sur l'OF
                # carrier ; fallback type_OF dossier (lower) si pas d'OF actif.
                "flow": self._dashboard_flow_code(active_prod, d),
                "is_fab_magasin": False,
                # v19.0.33.0.125 (Augustin 2026-05-25) — chariot affecté
                # au dossier (pastille colorée sur card).
                **self._serialize_dossier_chariot(d),
            }
            # WO assemblage actif sur cette MO. v3.24-g (2026-05-15) : la
            # branche else pointait vers qual_wc_ids (CQ Final) qui n'existe
            # plus → on cible maintenant systématiquement le WC Fabrication
            # (mont) qui porte aussi le CQ Final.
            # v19.0.33.0.124 (Augustin) : inclut aussi state="blocked" pour
            # afficher le WO Fab planifié même quand les Rectif en amont
            # ne sont pas done.
            wc_ids = mont_wc_ids
            if wc_ids and d.production_ids:
                wo = Workorder.search([
                    ("refurbish_order_id", "in", d.production_ids.ids),
                    ("workcenter_id", "in", wc_ids),
                    ("state", "in", ["blocked", "ready", "progress"]),
                ] + self._dashboard_active_mo_domain(), limit=1)
                if wo:
                    # v19.0.33.0.157 (Augustin 2026-05-26) — "Bloqué" doit
                    # ressortir visuellement : c'est l'info clé pour l'opérateur
                    # qui scanne ses cards. Couleur warning (orange) au lieu de
                    # secondary (gris invisible).
                    state_label_wo = {
                        "blocked":  "Bloqué",
                        "ready":    "À démarrer",
                        "progress": "En cours",
                    }
                    state_color_wo = {
                        "blocked":  "warning",
                        "ready":    "info",
                        "progress": "success",
                    }
                    # v19.0.33.0.160 — expose wo_block_* + wo_timing_* dans le
                    # payload pour la card refondue (chariot GROS + double badge).
                    status_extra = self._serialize_wo_status(wo)
                    entry["workorder"] = {
                        "id": wo.id,
                        "name": wo.name,
                        "state": wo.state,
                        "state_label": state_label_wo.get(wo.state, wo.state),
                        "state_color": state_color_wo.get(wo.state, "secondary"),
                        # v19.0.39.x — même flux que l'OF carrier de la carte.
                        "flow": self._dashboard_flow_code(active_prod, d),
                        # v19.0.38.143.0 — badge statut unifié (comme diag/rectif).
                        **self._engine_card_statut(
                            wo, d,
                            "no_go" if d.state == "refuse" else (
                                "go" if d.state in (
                                    "magasin", "magasin_reception_validee",
                                    "rectification", "prep_assemblage", "assemblage",
                                    "cq_final", "pret_livrer", "livre",
                                ) else "pending"
                            ),
                        ),
                        "wo_block_label": status_extra.get("wo_block_label", ""),
                        "wo_block_color": status_extra.get("wo_block_color", ""),
                        # v19.0.38.196.0 (Inc M) — raison de blocage sur la carte fab.
                        "wo_block_reason": status_extra.get("wo_block_reason", ""),
                        "wo_timing_label": status_extra.get("wo_timing_label", ""),
                        "wo_timing_color": status_extra.get("wo_timing_color", ""),
                        "date_start_fmt": (
                            wo.date_start.strftime("%d/%m %H:%M")
                            if wo.date_start else ""
                        ),
                        "user_name": (
                            wo.user_id.name if "user_id" in wo._fields and wo.user_id
                            else (wo.refurbish_order_id.user_id.name if wo.refurbish_order_id and wo.refurbish_order_id.user_id else "")
                        ),
                    }
            dossiers_data.append(entry)

        # 14.74 : planning adaptatif selon date_range (jour/semaine/mois)
        anchor_offset = int(f.get("planning_offset") or 0)
        view_mode_a = f.get("planning_view") or "day"
        date_range_a = f.get("date_range")
        window_a = self._resolve_planning_window(date_range_a, anchor_offset, view_mode_a)
        planning = []
        for bucket in window_a["buckets"]:
            b_start = fields.Date.from_string(bucket["date"])
            b_end = fields.Date.from_string(bucket["date_end"])
            day_doss = []
            for d in dossiers:
                if (d.date_expected_delivery
                        and b_start <= d.date_expected_delivery <= b_end):
                    day_doss.append({
                        "id": d.id,
                        "name": d.name,
                        "motor_ref": d.lot_id.name if d.lot_id else "",
                    })
            planning.append({
                "date": bucket["date"],
                "date_end": bucket["date_end"],
                "label": bucket["label"],
                "dossiers": day_doss,
                "count": len(day_doss),
            })
        planning_meta = {
            "mode": window_a["mode"],
            "start_date": window_a["start_date"],
            "end_date": window_a["end_date"],
            "anchor_offset": anchor_offset,
            "has_prev": window_a.get("has_prev", False),
            "has_next": window_a.get("has_next", False),
            "total": window_a.get("total", len(window_a["buckets"])),
        }

        # v19.0.39.x (Augustin 2026-06-10) — FABRICATION MAGASIN (réassort,
        # workflow_type=magasin_batch) FONDUE dans la liste unique ci-dessus.
        # Avant : 2 cases distinctes (carte pauvre à part). Maintenant : ces OF
        # n'ont PAS de dossier client mais on les rend dans le MÊME format de
        # carte (moteur/pièce en hero, étiquette de flux « Fab. magasin », bouton
        # Démarrer) et on les MÉLANGE aux OF clients, triés par échéance (les OF
        # magasin n'ont pas de delai_deadline → ils tombent en fin de liste).
        # Pastilles non-lu des OF clients AVANT d'ajouter les pseudo-cartes
        # magasin (qui s'annotent contre un autre modèle, cf plus bas).
        self._annotate_unread(dossiers_data, "engine.dossier")

        fab_magasin_count = 0
        fab_magasin_entries = []
        mb_orders = self.env["engine.refurbish.order"].search([
            ("workflow_type", "=", "magasin_batch"),
            ("state", "in", ["confirmed", "in_progress"]),
            ("parent_refurbish_order_id", "=", False),
        ], order="id desc", limit=30)
        for mb in mb_orders:
            fab_magasin_count += 1
            asm = mb.operation_ids.filtered(
                lambda o: o.operation_type == "assembly"
                and o.state not in ("done", "cancel")
            )[:1]
            reason = ""
            if asm:
                try:
                    reason = asm._engine_start_blocking_reason() or ""
                except Exception:  # noqa: BLE001 — robustesse dashboard
                    reason = ""
            entry = {
                "id": mb.id,
                "name": mb.name,
                "dossier_ref": "",
                "child_suboff_count": 0,
                "child_suboff_names": [],
                "state": mb.state,
                "state_label": "Réassort stock",
                "state_color": "secondary",
                "partner_name": "",
                "motor_ref": "",
                "motor_model_name": (
                    mb.refurbished_product_id.display_name
                    if mb.refurbished_product_id else mb.name
                ),
                "delai_status": None,
                "delai_label": "",
                "production_id": mb.id,
                "production_name": mb.name,
                "flow_badge": flow_badge_map["magasin_batch"],
                # v19.0.39.x — flux fab magasin (bordure gauche violette).
                "flow": "magasin_batch",
                # Carte « pseudo-dossier magasin » : pas de dossier réel → le clic
                # ouvre directement l'OF (production_id pointe sur l'OF magasin).
                "is_fab_magasin": True,
                "chariot_name": "",
                "chariot_color": "",
                # WO assemblage exposé comme « workorder » de la carte → le bouton
                # Démarrer (state=ready, non bloqué) marche comme pour un OF client.
                "workorder": ({
                    "id": asm.id,
                    "name": mb.name,
                    "state": asm.state,
                    "flow": "magasin_batch",
                    "state_label": {
                        "ready": "À démarrer", "progress": "En cours",
                        "blocked": "Bloqué",
                    }.get(asm.state, asm.state),
                    "state_color": {
                        "ready": "info", "progress": "success",
                        "blocked": "warning",
                    }.get(asm.state, "secondary"),
                    "wo_block_reason": reason,
                    "date_start_fmt": "",
                } if asm else None),
            }
            fab_magasin_entries.append(entry)

        # Pastilles non-lu des OF magasin contre engine.refurbish.order, puis
        # fusion dans la liste unique (après les OF clients triés par échéance).
        self._annotate_unread(fab_magasin_entries, "engine.refurbish.order")
        dossiers_data.extend(fab_magasin_entries)

        for day in planning:
            self._annotate_unread(day.get("dossiers") or [], "engine.dossier")

        # KPIs (counts globaux quel que soit le filtre actif)
        return {
            "kpis": {
                "a_assembler": Dossier.search_count([("state", "=", "prep_assemblage"), ("active", "=", True)]),
                "en_cours":    Dossier.search_count([("state", "=", "assemblage"), ("active", "=", True)]),
                "en_cq_final": Dossier.search_count([("state", "=", "cq_final"), ("active", "=", True)]),
                "pret_livrer": Dossier.search_count([("state", "=", "pret_livrer"), ("active", "=", True)]),
                "fab_magasin": fab_magasin_count,
            },
            "dossiers": dossiers_data,
            "planning_days": planning,
            "planning_meta": planning_meta,
        }

    # ----------------------------------------------------------------
    # Sous-dashboard Logistique (ex Reception + envois sortants)
    # ----------------------------------------------------------------
    @api.model
    def _get_logistique_payload(self, filters):
        """Receptions moteurs + pieces fournisseurs + envois sortants."""
        from datetime import timedelta
        Picking = self.env["stock.picking"]
        today = fields.Date.today()

        # Augustin 2026-05-03 (S7) : filtre période sur scheduled_date
        f = filters or {}
        dt_from, dt_to = self._resolve_date_range(f.get("date_range"))
        date_dom = []
        if dt_from:
            date_dom.append(("scheduled_date", ">=", fields.Datetime.to_string(dt_from)))
        if dt_to:
            date_dom.append(("scheduled_date", "<=", fields.Datetime.to_string(dt_to)))

        # Moteurs a recevoir (incoming picking type lie a un dossier)
        moteurs = Picking.search(
            [
                ("picking_type_id.code", "=", "incoming"),
                ("dossier_id", "!=", False),
                ("state", "in", ["draft", "confirmed", "assigned", "partially_available", "waiting"]),
            ] + date_dom,
            order="scheduled_date asc",
            limit=50,
        )

        # v19.0.38.282.0 (Augustin 2026-06-10) — RÉCEPTION PIÈCES FOURNISSEURS
        # DÉPLACÉE vers le dashboard MAGASIN (le réceptionnaire ne gère que les
        # moteurs clients ; le magasin réceptionne les pièces achetées). Plus de
        # bucket `pieces` ici. cf engine.dashboard._get_magasin_reception_fournisseurs_cards.
        pieces = Picking.browse()

        # Envois sortants — v3.11.13 (2026-05-09) : split en deux buckets pour
        # alimenter les chips "À livrer" (en attente départ) et "Expédition en
        # cours" (validés ou en transit, pas encore archivés).
        envois_a_livrer = Picking.search(
            [
                ("picking_type_id.code", "=", "outgoing"),
                ("state", "in", ["draft", "confirmed", "waiting", "partially_available"]),
            ] + date_dom,
            order="scheduled_date asc",
            limit=50,
        )
        envois_en_cours = Picking.search(
            [
                ("picking_type_id.code", "=", "outgoing"),
                ("state", "in", ["assigned", "done"]),
                ("date_done", "=", False),
            ] + date_dom,
            order="scheduled_date asc",
            limit=50,
        )
        # Compat : `envois` global = union, conservé pour les payloads existants
        # qui consomment `data.envois` (ex: KPI total).
        envois = envois_a_livrer | envois_en_cours

        def serialize_picking(p, envoi_type=None):
            data = {
                "id": p.id,
                "name": p.name,
                "state": p.state,
                "scheduled_date": fields.Datetime.to_string(p.scheduled_date) if p.scheduled_date else "",
                "partner_name": p.partner_id.name if p.partner_id else "",
                "dossier_name": p.dossier_id.name if (
                    "dossier_id" in p._fields and p.dossier_id
                ) else "",
                # v19.0.39.x — flux du dossier rattaché (bordure gauche carte
                # réception/livraison). Vide pour un transfert hors dossier
                # (retour fournisseur…). type_OF du dossier (lower).
                "flow": (
                    (p.dossier_id.type_OF or "").lower()
                    if ("dossier_id" in p._fields and p.dossier_id) else ""
                ),
                # Odoo 19 : move_ids_without_package supprime, utiliser move_ids
                "line_count": len(p.move_ids),
            }
            if envoi_type:
                data["envoi_type"] = envoi_type
            return data

        # Type d'envoi (livraison reconditionne vs retour NO GO)
        def label_envoi(p):
            if "dossier_id" in p._fields and p.dossier_id and p.dossier_id.state == "refuse":
                return "Retour NO GO"
            return "Livraison"

        # v19.0.38.165.0 (Augustin 2026-06-08) — split « À livrer » en 2 buckets
        # moteur vs pièces (symétrie avec la réception). Discriminant = type de
        # flux du dossier : MATCHING/ES/GARANTIE expédient le moteur entier
        # (livraison ou retour NO GO du moteur) ; USINAGE expédie des pièces
        # seules. Un envoi sans dossier moteur (retour fournisseur, etc.) → pièces.
        def _is_motor_shipment(p):
            if "dossier_id" in p._fields and p.dossier_id:
                return p.dossier_id.type_OF in ("MATCHING", "ES", "GARANTIE")
            return False

        envois_a_livrer_moteurs = envois_a_livrer.filtered(_is_motor_shipment)
        envois_a_livrer_pieces = envois_a_livrer - envois_a_livrer_moteurs

        envois_a_livrer_data = [serialize_picking(p, envoi_type=label_envoi(p)) for p in envois_a_livrer]
        envois_a_livrer_moteurs_data = [serialize_picking(p, envoi_type=label_envoi(p)) for p in envois_a_livrer_moteurs]
        envois_a_livrer_pieces_data = [serialize_picking(p, envoi_type=label_envoi(p)) for p in envois_a_livrer_pieces]
        envois_en_cours_data = [serialize_picking(p, envoi_type=label_envoi(p)) for p in envois_en_cours]
        envois_data = envois_a_livrer_data + envois_en_cours_data  # compat existant

        # KPIs
        en_retard = sum(
            1 for q in (moteurs | pieces | envois)
            if q.scheduled_date and q.scheduled_date.date() < today
        )

        moteurs_data = [serialize_picking(p) for p in moteurs]
        pieces_data = [serialize_picking(p) for p in pieces]

        # Annotation pastilles element-level (Augustin 2026-05-03)
        self._annotate_unread(moteurs_data, "stock.picking")
        self._annotate_unread(pieces_data, "stock.picking")
        self._annotate_unread(envois_data, "stock.picking")
        # Les buckets splités sont des dicts distincts → annoter séparément.
        self._annotate_unread(envois_a_livrer_moteurs_data, "stock.picking")
        self._annotate_unread(envois_a_livrer_pieces_data, "stock.picking")

        return {
            "kpis": {
                "moteurs_a_recevoir":   len(moteurs),
                "pieces_a_recevoir":    len(pieces),
                "a_livrer":             len(envois_a_livrer),
                "expedition_en_cours":  len(envois_en_cours),
                "a_expedier":           len(envois),  # compat
                "en_retard":            en_retard,
            },
            "moteurs_a_recevoir":  moteurs_data,
            "pieces_a_recevoir":   pieces_data,
            "envois":              envois_data,  # compat
            # v3.11.13 (2026-05-09) : 2 listes séparées pour les chips métier.
            "envois_a_livrer":     envois_a_livrer_data,
            # v19.0.38.165.0 : « À livrer » splité moteur vs pièces (2 colonnes).
            "envois_a_livrer_moteurs": envois_a_livrer_moteurs_data,
            "envois_a_livrer_pieces":  envois_a_livrer_pieces_data,
            "envois_en_cours":     envois_en_cours_data,
        }

    # ----------------------------------------------------------------
    # Sous-dashboard Direction (refonte 2026-05-02 : par onglet de service)
    # ----------------------------------------------------------------
    @api.model
    def _get_direction_payload(self, filters):
        """Tour de controle KPIs reels par onglet de service.

        Refonte 2026-05-02 : passe d'un layout 2x2 fige (4 zones) a 7 onglets
        de service (global / commercial / demontage / magasin / usinage /
        assemblage / logistique). Chaque tuile peut etre cliquable (action
        ir.actions.act_window) pour drill-down.
        """
        from datetime import timedelta
        Sale = self.env["sale.order"]
        Production = self.env["engine.refurbish.order"]
        Workorder = self.env["engine.refurbish.operation"]
        Picking = self.env["stock.picking"]
        Dossier = self.env["engine.dossier"]
        AccountMove = self.env["account.move"]
        Tmpl = self.env["product.template"]

        today = fields.Date.today()
        first_day_month = today.replace(day=1)

        def signal_for(value, warn_threshold=None, danger_threshold=None, inverted=False):
            """Retourne 'good'/'warning'/'danger'/'neutral' selon seuils.
            inverted=True => valeur basse = bonne (ex: retards)."""
            if value is None:
                return "neutral"
            if danger_threshold is not None and ((not inverted and value >= danger_threshold) or
                                                  (inverted and value >= danger_threshold)):
                return "danger"
            if warn_threshold is not None and ((not inverted and value >= warn_threshold) or
                                                (inverted and value >= warn_threshold)):
                return "warning"
            return "good" if value > 0 else "neutral"

        # ---- Ventes / Commercial ----
        sales_month = Sale.search([
            ("state", "=", "sale"),
            ("date_order", ">=", str(first_day_month)),
        ])
        ca_mois = sum(s.amount_untaxed for s in sales_month)

        invoices_overdue = AccountMove.search([
            ("move_type", "=", "out_invoice"),
            ("payment_state", "in", ["not_paid", "partial"]),
            ("invoice_date_due", "<", str(today)),
        ])
        ar_overdue = sum(i.amount_residual for i in invoices_overdue)

        commercial_tiles = [
            {
                "id": "ca_month",
                "label": "CA mois (HT)",
                "value": "%d €" % int(ca_mois),
                "icon": "fa-euro",
                "signal": "good" if ca_mois > 0 else "neutral",
                "hint": "Commandes confirmées du mois en cours",
            },
            {
                "id": "orders_active",
                "label": "Commandes en cours",
                "value": Sale.search_count([("state", "=", "sale")]),
                "icon": "fa-shopping-cart",
                "signal": "good",
                "action": {
                    "type": "ir.actions.act_window",
                    "res_model": "sale.order",
                    "name": "Commandes en cours",
                    "view_mode": "list,form",
                    "domain": [("state", "=", "sale")],
                },
            },
            {
                "id": "ar_overdue",
                "label": "Créances échues",
                "value": "%d €" % int(ar_overdue),
                "icon": "fa-exclamation-triangle",
                "signal": "danger" if ar_overdue > 10000 else ("warning" if ar_overdue > 0 else "good"),
                "hint": "%d facture(s)" % len(invoices_overdue),
                "action": {
                    "type": "ir.actions.act_window",
                    "res_model": "account.move",
                    "name": "Factures en retard",
                    "view_mode": "list,form",
                    "domain": [
                        ("move_type", "=", "out_invoice"),
                        ("payment_state", "in", ["not_paid", "partial"]),
                        ("invoice_date_due", "<", str(today)),
                    ],
                },
            },
            {
                "id": "dossiers_devis",
                "label": "Dossiers en devis",
                "value": Dossier.search_count([
                    ("state", "in", ["accueil", "devis", "devis_confirme", "acompte"]),
                    ("active", "=", True),
                ]),
                "icon": "fa-file-text-o",
                "signal": "neutral",
            },
        ]

        # ---- Demontage / Sablage ----
        # v3.24-g (2026-05-15) : METR/QUAL supprimés du module.
        demo_wc_ids = self._resolve_workcenter_ids(["demo", "sand"])
        wo_amont_actifs = Workorder.search_count([
            ("state", "in", ["ready", "progress"]),
            ("workcenter_id", "in", demo_wc_ids),
        ] + self._dashboard_active_mo_domain()) if demo_wc_ids else 0
        # Augustin 2026-05-03 : seuil parametrable (cf company)
        cutoff_24h = fields.Datetime.now() - timedelta(
            hours=self.env.company.engine_dashboard_blocked_alert_hours or 24
        )
        wo_blocked = Workorder.search_count([
            ("state", "=", "blocked"),
            ("workcenter_id", "in", demo_wc_ids),
            ("write_date", "<=", cutoff_24h),
        ] + self._dashboard_active_mo_domain()) if demo_wc_ids else 0
        attente_client = Dossier.search_count([
            ("state", "=", "attente_client"),
            ("active", "=", True),
        ])

        demontage_tiles = [
            {
                "id": "wo_actifs", "label": "WO actifs", "value": wo_amont_actifs,
                "icon": "fa-cogs", "signal": "good",
                "action": {
                    "type": "ir.actions.act_window", "res_model": "engine.refurbish.operation",
                    "name": "WO atelier amont", "view_mode": "list,form",
                    "domain": [("state", "in", ["ready", "progress"]),
                               ("workcenter_id", "in", demo_wc_ids)]
                              + self._dashboard_active_mo_domain(),
                },
            },
            {
                "id": "wo_blocked", "label": "Bloqués > 24h", "value": wo_blocked,
                "icon": "fa-ban",
                "signal": "danger" if wo_blocked > 0 else "good",
                "action": {
                    "type": "ir.actions.act_window", "res_model": "engine.refurbish.operation",
                    "name": "WO bloqués > 24h", "view_mode": "list,form",
                    "domain": [("state", "=", "blocked"),
                               ("workcenter_id", "in", demo_wc_ids)]
                              + self._dashboard_active_mo_domain(),
                },
            },
            {
                "id": "attente_client", "label": "Attente GO client",
                "value": attente_client,
                "icon": "fa-user-clock", "signal": "warning" if attente_client > 0 else "neutral",
                "action": {
                    "type": "ir.actions.act_window", "res_model": "engine.dossier",
                    "name": "Dossiers attente client", "view_mode": "list,form",
                    "domain": [("state", "=", "attente_client"), ("active", "=", True)],
                },
            },
            {
                "id": "demontage_actuels", "label": "En démontage actuel",
                "value": Dossier.search_count([
                    ("state", "in", ["demontage", "cq_demontage"]),
                    ("active", "=", True),
                ]),
                "icon": "fa-wrench", "signal": "good",
            },
        ]

        # ---- Magasin ----
        engines = Tmpl.search([
            ("is_engine_recondit", "=", True),
            ("active", "=", True),
        ]) if "is_engine_recondit" in Tmpl._fields else Tmpl.browse()
        constructibles = sum(int(t.constructible_units or 0) for t in engines if "constructible_units" in t._fields)
        attente_pieces = sum(1 for t in engines if "is_constructible" in t._fields and not t.is_constructible)

        magasin_tiles = [
            {
                "id": "constructibles", "label": "Moteurs assemblables",
                "value": constructibles, "icon": "fa-cube",
                "signal": "good" if constructibles > 0 else "neutral",
            },
            {
                "id": "attente_pieces", "label": "Modèles en attente pièces",
                "value": attente_pieces, "icon": "fa-hourglass-half",
                "signal": "warning" if attente_pieces > 0 else "good",
            },
            {
                "id": "rfq_draft", "label": "RFQ à valider",
                "value": self.env["purchase.order"].search_count([("state", "=", "draft")]),
                "icon": "fa-file-text", "signal": "neutral",
                "action": {
                    "type": "ir.actions.act_window", "res_model": "purchase.order",
                    "name": "RFQ en brouillon", "view_mode": "list,form",
                    "domain": [("state", "=", "draft")],
                },
            },
        ]

        # ---- Usinage ----
        usin_wc_ids = self._resolve_workcenter_ids(["usin"])
        usin_actifs = Workorder.search_count([
            ("state", "in", ["ready", "progress"]),
            ("workcenter_id", "in", usin_wc_ids),
        ] + self._dashboard_active_mo_domain()) if usin_wc_ids else 0
        usin_a_planifier = Workorder.search_count([
            ("state", "=", "blocked"),
            ("workcenter_id", "in", usin_wc_ids),
        ] + self._dashboard_active_mo_domain()) if usin_wc_ids else 0

        usinage_tiles = [
            {
                "id": "ops_actives", "label": "Opérations en cours", "value": usin_actifs,
                "icon": "fa-cogs", "signal": "good",
            },
            {
                "id": "ops_a_planifier", "label": "À planifier", "value": usin_a_planifier,
                "icon": "fa-calendar-plus-o", "signal": "neutral",
            },
            {
                "id": "rectif_dossiers", "label": "Dossiers en rectification",
                "value": Dossier.search_count([
                    ("state", "=", "rectification"), ("active", "=", True),
                ]),
                "icon": "fa-paper-plane", "signal": "neutral",
            },
            {
                "id": "type_usinage", "label": "Dossiers USINAGE",
                "value": Dossier.search_count([
                    ("type_OF", "=", "USINAGE"), ("active", "=", True),
                ]),
                "icon": "fa-folder-open", "signal": "neutral",
                "action": {
                    "type": "ir.actions.act_window", "res_model": "engine.dossier",
                    "name": "Dossiers USINAGE", "view_mode": "list,form",
                    "domain": [("type_OF", "=", "USINAGE"), ("active", "=", True)],
                },
            },
        ]

        # ---- Assemblage ----
        assemblage_tiles = [
            {
                "id": "a_assembler", "label": "À assembler",
                "value": Dossier.search_count([
                    ("state", "=", "prep_assemblage"), ("active", "=", True),
                ]),
                "icon": "fa-list-ol", "signal": "neutral",
            },
            {
                "id": "en_assemblage", "label": "En assemblage",
                "value": Dossier.search_count([
                    ("state", "=", "assemblage"), ("active", "=", True),
                ]),
                "icon": "fa-cogs", "signal": "good",
            },
            {
                "id": "cq_final", "label": "En CQ final",
                "value": Dossier.search_count([
                    ("state", "=", "cq_final"), ("active", "=", True),
                ]),
                "icon": "fa-check-circle", "signal": "good",
            },
            {
                "id": "pret_livrer", "label": "Prêts à livrer",
                "value": Dossier.search_count([
                    ("state", "=", "pret_livrer"), ("active", "=", True),
                ]),
                "icon": "fa-truck", "signal": "good",
                "action": {
                    "type": "ir.actions.act_window", "res_model": "engine.dossier",
                    "name": "Prêts à livrer", "view_mode": "list,form",
                    "domain": [("state", "=", "pret_livrer"), ("active", "=", True)],
                },
            },
        ]

        # ---- Logistique ----
        log_in_count = Picking.search_count([
            ("picking_type_id.code", "=", "incoming"),
            ("state", "in", ["confirmed", "assigned", "waiting"]),
        ])
        log_out_count = Picking.search_count([
            ("picking_type_id.code", "=", "outgoing"),
            ("state", "in", ["confirmed", "assigned", "waiting"]),
        ])
        log_late = Picking.search_count([
            ("state", "in", ["confirmed", "assigned", "waiting"]),
            ("scheduled_date", "<", str(today)),
        ])
        log_today = Picking.search_count([
            ("state", "=", "done"),
            ("date_done", ">=", str(today)),
        ])

        logistique_tiles = [
            {
                "id": "log_in", "label": "À réceptionner", "value": log_in_count,
                "icon": "fa-download", "signal": "neutral",
            },
            {
                "id": "log_out", "label": "À expédier", "value": log_out_count,
                "icon": "fa-upload", "signal": "good" if log_out_count > 0 else "neutral",
            },
            {
                "id": "log_late", "label": "En retard", "value": log_late,
                "icon": "fa-exclamation-triangle",
                "signal": "danger" if log_late > 0 else "good",
            },
            {
                "id": "log_today", "label": "Traités aujourd'hui", "value": log_today,
                "icon": "fa-check", "signal": "good",
            },
        ]

        # ---- Global (overview cross-services) ----
        retards_critiques = Dossier.search_count([
            ("delai_deadline", "!=", False),
            ("delai_deadline", "<", fields.Datetime.now()),
            ("state", "not in", ["livre", "archive", "refuse"]),
            ("active", "=", True),
        ])
        of_en_cours = Production.search_count([("state", "in", ["confirmed", "in_progress"])])
        dossiers_actifs = Dossier.search_count([
            ("active", "=", True),
            ("state", "not in", ["livre", "archive", "refuse"]),
        ])

        # v19.0.38.120.0 — bloc costing « moteurs livrés » retiré (les 4 tuiles
        # qu'il alimentait ont migré vers Commerce > Rentabilité, plus complet).

        global_tiles = [
            {
                "id": "dossiers_actifs", "label": "Dossiers actifs", "value": dossiers_actifs,
                "icon": "fa-folder-open", "signal": "good",
                "action": {
                    "type": "ir.actions.act_window", "res_model": "engine.dossier",
                    "name": "Dossiers actifs", "view_mode": "list,form",
                    "domain": [("active", "=", True),
                               ("state", "not in", ["livre", "archive", "refuse"])],
                },
            },
            {
                "id": "of_en_cours", "label": "OF en cours", "value": of_en_cours,
                "icon": "fa-cogs", "signal": "good",
                "action": {
                    "type": "ir.actions.act_window", "res_model": "engine.refurbish.order",
                    "name": "OF en cours", "view_mode": "list,form",
                    "domain": [("state", "in", ["confirmed", "in_progress"])],
                },
            },
            {
                "id": "retards", "label": "Retards critiques", "value": retards_critiques,
                "icon": "fa-exclamation-triangle",
                "signal": "danger" if retards_critiques > 0 else "good",
                "action": {
                    "type": "ir.actions.act_window", "res_model": "engine.dossier",
                    "name": "Dossiers en retard", "view_mode": "list,form",
                    "domain": [("delai_deadline", "<", fields.Datetime.now()),
                               ("state", "not in", ["livre", "archive", "refuse"])],
                },
            },
            {
                "id": "ca_mois", "label": "CA mois", "value": "%d €" % int(ca_mois),
                "icon": "fa-euro",
                "signal": "good" if ca_mois > 0 else "neutral",
                "hint": "Commandes confirmées",
            },
            # v19.0.38.120.0 — Les 4 KPI coût/marge « moteurs livrés » ont été
            # RETIRÉS de Global : ils restaient à 0 tant qu'aucun moteur n'était
            # livré (effet « tuile cassée ») et doublonnaient l'onglet Commerce >
            # Rentabilité, qui couvre désormais coût + marge (livrés + en cours)
            # de façon complète. Global = synthèse cross-service nette.
        ]

        return {
            "tabs": {
                "global":     global_tiles,
                "commercial": commercial_tiles,
                "demontage":  demontage_tiles,
                "magasin":    magasin_tiles,
                "usinage":    usinage_tiles,
                "assemblage": assemblage_tiles,
                "logistique": logistique_tiles,
            },
            # Bloc KPI ventes (CA, top vendeurs, ventilation pays) — piloté par
            # la période choisie dans l'onglet Ventes (défaut mois).
            "ventes": self._get_direction_ventes_data(
                (filters or {}).get("ventes_period") or "month"
            ),
            # v3.11.16 (2026-05-09) : dossiers à planifier par le dir prod.
            # v19.0.38.173.0 — source unique = activité « À planifier » ouverte
            # (créée au GO client pour MATCHING/GARANTIE). Colonne « à revoir »
            # supprimée (concept fondu dans cette planification post-accord).
            "dossiers_to_plan": self.get_dossiers_to_plan(),
        }

    # ----------------------------------------------------------------
    # Inc M (v19.0.38.205.0) — vue chef TRANSVERSALE des OF bloqués
    # ----------------------------------------------------------------
    @api.model
    def _engine_block_actor(self, reason):
        """Déduit QUI doit agir depuis la raison de blocage (heuristique texte).
        Fragile si les messages du gate évoluent ; un code-raison structuré serait
        plus robuste (hors périmètre Inc M)."""
        r = (reason or "").lower()
        if (
            "fourniture magasin" in r or "fournir la zone" in r
            or "magasin doit" in r or "incomplètes" in r
        ):
            return _("Magasinier — fournir la zone")
        if "accord client" in r or "attente go" in r or "go client" in r:
            return _("Commerce — accord client")
        if "nomenclature" in r or "bom" in r:
            return _("Magasin & Achats — créer la BOM")
        if "précédente" in r or "sous-of" in r or "non terminé" in r:
            return _("Opérateur amont — finir l'étape précédente")
        return _("À vérifier")

    def _engine_block_summary(self, reason):
        """v19.0.38.215.0 — Étiquette COURTE du blocage (la carte « OF bloqués »
        montrait la phrase complète du gate = trop de bruit). La raison détaillée
        reste disponible en infobulle (title). Catégorise par mots-clés (même
        heuristique que _engine_block_actor)."""
        r = (reason or "").lower()
        if "fourniture magasin" in r or "fournir la zone" in r or "magasin doit" in r:
            return _("En attente fourniture magasin")
        if "incomplètes" in r or "incomplete" in r:
            return _("Pièces incomplètes")
        if "accord client" in r or "attente go" in r or "go client" in r:
            return _("En attente accord client (Go)")
        if "nomenclature" in r or "bom" in r:
            return _("Nomenclature manquante")
        if "sous-of" in r:
            return _("Sous-OF non terminés")
        if "précédente" in r or "non terminé" in r:
            return _("Étape amont non terminée")
        if "réception" in r or "moteur" in r or "vin" in r:
            return _("Moteur non réceptionné")
        return _("Démarrage bloqué")

    @api.model
    def _get_dirprod_of_bloques(self, limit=80):
        """Liste TRANSVERSALE (tous flux) des opérations BLOQUÉES au démarrage,
        avec la raison + l'acteur à solliciter — la vue « tour de contrôle » du
        chef / directeur de production.

        Source = le gate réel `_engine_start_blocking_reason` (et NON un état
        'blocked', qui n'existe pas sur engine.refurbish.operation). Une op est
        bloquée si elle est prête à être considérée (ready/pending) mais que le
        gate refuse son démarrage : prédécesseur non fini, accord client manquant,
        zone non fournie par le magasin… Couvre matching/ES/garantie/usinage/fab.
        """
        Workorder = self.env["engine.refurbish.operation"]
        domain = [("state", "in", ("ready", "pending"))]
        domain += self._dashboard_active_mo_domain()
        rows = []
        for wo in Workorder.search(domain, order="id"):
            try:
                reason = wo._engine_start_blocking_reason()
            except Exception:  # noqa: BLE001 — robustesse dashboard
                reason = False
            if not reason:
                continue
            data = self._serialize_workorder(wo)
            dossier = (
                wo.refurbish_order_id.dossier_id
                if wo.refurbish_order_id else False
            )
            data["type_OF"] = dossier.type_OF if dossier else ""
            data["block_actor"] = self._engine_block_actor(reason)
            # v19.0.38.215.0 — étiquette courte (carte) + raison complète (infobulle).
            data["block_short"] = self._engine_block_summary(reason)
            data["block_reason_full"] = reason
            rows.append(data)
            if len(rows) >= limit:
                break
        return rows

    # ----------------------------------------------------------------
    # Sous-dashboard Direction production
    # ----------------------------------------------------------------
    @api.model
    def _get_direction_production_payload(self, filters):
        """Vision direction orientee flux de production.

        Contrairement a l'onglet Direction general, cette vue suit la chaine
        atelier : a planifier -> demontage -> magasin -> rectification ->
        assemblage. Les WO visibles respectent le garde-fou OF planifie.
        """
        from datetime import timedelta

        filters = filters or {}
        tab = filters.get("tab") or "chaine"
        Dossier = self.env["engine.dossier"]
        Production = self.env["engine.refurbish.order"]
        Workorder = self.env["engine.refurbish.operation"]
        Product = self.env["product.template"]
        Lot = self.env["stock.lot"]
        Purchase = self.env["purchase.order"]

        # v3.24-g (2026-05-15) : METR/QUAL supprimés du module.
        demo_wc_ids = self._resolve_workcenter_ids(["demo", "sand"])
        # Augustin 2026-05-03 (S1) : usin_wc_ids (ex usin_wc_ids) — fusion
        # rectification dans usinage. UI dit "Usinage" partout.
        usin_wc_ids = self._resolve_workcenter_ids(["usin"])
        mont_wc_ids = self._resolve_workcenter_ids(["mont"])
        active_mo_domain = self._dashboard_active_mo_domain()

        def prod_data(prod):
            return {
                "id": prod.id,
                "name": prod.name or "",
                "state": prod.state or "",
                "scheduling_state": getattr(prod, "scheduling_state", "") or "",
                "product_name": prod.refurbished_product_id.display_name if prod.refurbished_product_id else "",
                "dossier_name": prod.dossier_id.name if prod.dossier_id else "",
                "motor_ref": prod.lot_id.name if prod.lot_id else "",
                "date_start": fields.Datetime.to_string(prod.date_start) if prod.date_start else "",
                # v19.0.39.x — flux de l'OF (bordure gauche carte « à planifier »).
                "flow": self._dashboard_flow_code(prod, prod.dossier_id),
            }

        def wo_data(wo):
            data = self._serialize_workorder(wo)
            data.update({
                "user_name": wo.user_id.name if "user_id" in wo._fields and wo.user_id else "",
                "date_finished": fields.Datetime.to_string(wo.date_finished) if wo.date_finished else "",
            })
            return data

        def lot_data(lot):
            return {
                "id": lot.id,
                "name": lot.name or "",
                "product_name": lot.product_id.display_name if lot.product_id else "",
                "repair_state": getattr(lot, "repair_state", "") or "",
            }

        mo_to_plan_domain = [
            ("lot_id", "!=", False),
            ("state", "in", ["draft", "confirmed", "in_progress"]),
        ]
        if "scheduling_state" in Production._fields:
            mo_to_plan_domain.append(("scheduling_state", "=", "to_plan"))
        mo_to_plan = Production.search(mo_to_plan_domain, order="create_date asc", limit=40)

        demo_active_domain = [
            ("state", "in", ["ready", "progress", "blocked"]),
            "|", ("refurbish_order_id.lot_id", "!=", False),
            ("refurbish_order_id.workflow_type", "=", "magasin_batch"),
        ] + active_mo_domain
        if demo_wc_ids:
            demo_active_domain.append(("workcenter_id", "in", demo_wc_ids))
        demo_wos = Workorder.search(demo_active_domain, order="date_start asc, id asc", limit=80)

        # v19.0.37.33.0 : la liste "WO à planifier" du chef couvre TOUS les
        # postes engine (démontage/sablage + rectif + fab), pas seulement le
        # démontage. Sans ça, un WO Rectif/Fab non daté restait invisible côté
        # opérateur (le domaine opérateur exige date_start) ET absent de la
        # liste à planifier → opérateur bloqué silencieusement.
        plan_wc_ids = list(set(demo_wc_ids + usin_wc_ids + mont_wc_ids))
        wo_to_plan_domain = [
            ("state", "in", ["ready", "blocked"]),
            "|", ("refurbish_order_id.lot_id", "!=", False),
            ("refurbish_order_id.workflow_type", "=", "magasin_batch"),
            ("date_start", "=", False),
        ] + active_mo_domain
        if plan_wc_ids:
            wo_to_plan_domain.append(("workcenter_id", "in", plan_wc_ids))
        wo_to_plan = Workorder.search(wo_to_plan_domain, order="refurbish_order_id, workcenter_id, id", limit=60)

        today = fields.Date.today()
        demo_planning_wos = Workorder.search([
            ("state", "in", ["ready", "progress", "blocked"]),
            ("date_start", ">=", str(today)),
            ("date_start", "<=", str(today + timedelta(days=7))),
        ] + active_mo_domain + ([("workcenter_id", "in", demo_wc_ids)] if demo_wc_ids else []), order="date_start asc")
        days_fr = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"]
        demontage_planning = []
        for offset in range(7):
            day = today + timedelta(days=offset)
            day_wos = demo_planning_wos.filtered(
                lambda w: w.date_start and w.date_start.date() == day
            )
            demontage_planning.append({
                "date": str(day),
                "label": days_fr[day.weekday()],
                "workorders": [wo_data(w) for w in day_wos],
            })

        constructible_domain = [("is_engine_recondit", "=", True), ("active", "=", True)]
        engines = Product.search(constructible_domain, order="bestseller_rank asc, name asc")
        stock_alerts = self._get_magasin_alertes_top(limit=12)
        # v19.0.38.158.0 (Lot 2 drop chariots) — la liste chariots (stock.package
        # in_use) du dashboard Direction prod est retirée : plus de chariots
        # logiciels, et le bloc « magasin.chariots » n'était plus affiché.
        pieces_to_repair = Lot.search([
            ("repair_state", "in", ["to_repair", "in_repair"]),
        ], limit=30) if "repair_state" in Lot._fields else Lot.browse()

        rect_domain = [
            ("state", "in", ["ready", "progress", "blocked"]),
            "|", ("refurbish_order_id.lot_id", "!=", False),
            ("refurbish_order_id.workflow_type", "=", "magasin_batch"),
        ] + active_mo_domain
        if usin_wc_ids:
            rect_domain.append(("workcenter_id", "in", usin_wc_ids))
        rect_orders = Workorder.search(rect_domain, order="date_start asc, id asc", limit=60)
        rect_to_dispatch = rect_orders.filtered(lambda w: not w.date_start or w.state == "blocked")

        # Augustin 2026-05-03 (S2bis) : planning 7 jours usinage pour le tab
        # Direction prod > Usinage. Filtre WO usinage avec date_start dans
        # la fenetre 7j.
        usinage_planning_wos = Workorder.search([
            ("state", "in", ["ready", "progress", "blocked"]),
            ("date_start", ">=", str(today)),
            ("date_start", "<=", str(today + timedelta(days=7))),
        ] + active_mo_domain + ([("workcenter_id", "in", usin_wc_ids)] if usin_wc_ids else []),
            order="date_start asc")
        usinage_planning = []
        for offset in range(7):
            day = today + timedelta(days=offset)
            day_wos = usinage_planning_wos.filtered(
                lambda w: w.date_start and w.date_start.date() == day
            )
            usinage_planning.append({
                "date": str(day),
                "label": days_fr[day.weekday()],
                "workorders": [wo_data(w) for w in day_wos],
            })

        assemblage_payload = self._get_assemblage_payload({"filter": "tous"})

        chain_steps = [
            {
                "id": "a_planifier",
                "label": "OF a planifier",
                "count": len(mo_to_plan),
                "signal": "warning" if mo_to_plan else "good",
                "icon": "fa-calendar-plus-o",
            },
            {
                "id": "demontage",
                "label": "WO demontage actifs",
                "count": len(demo_wos),
                "signal": "good" if demo_wos else "neutral",
                "icon": "fa-wrench",
            },
            {
                "id": "magasin",
                "label": "Moteurs assemblables",
                "count": sum(int(t.constructible_units or 0) for t in engines),
                "signal": "good" if sum(int(t.constructible_units or 0) for t in engines) else "neutral",
                "icon": "fa-archive",
            },
            {
                "id": "usinage",
                "label": "Usinages a dispatcher",
                "count": len(rect_to_dispatch),
                "signal": "warning" if rect_to_dispatch else "good",
                "icon": "fa-cogs",
            },
            {
                "id": "assemblage",
                "label": "OF assemblage",
                "count": len(assemblage_payload.get("dossiers", [])),
                "signal": "good" if assemblage_payload.get("dossiers") else "neutral",
                "icon": "fa-puzzle-piece",
            },
        ]

        kpis = {
            "mo_to_plan": len(mo_to_plan),
            "wo_to_plan": len(wo_to_plan),
            "demo_active": len(demo_wos),
            "constructible_units": sum(int(t.constructible_units or 0) for t in engines),
            "models_waiting_parts": sum(1 for t in engines if not t.is_constructible),
            "stock_alerts": len(stock_alerts),
            "usinage_to_dispatch": len(rect_to_dispatch),
            "assembly_queue": assemblage_payload.get("kpis", {}).get("a_assembler", 0),
            "assembly_progress": assemblage_payload.get("kpis", {}).get("en_cours", 0),
        }

        mo_to_plan_data = [prod_data(p) for p in mo_to_plan]
        wo_to_plan_data = [wo_data(w) for w in wo_to_plan]
        demo_wos_data = [wo_data(w) for w in demo_wos]
        magasin_models = [{
            "id": t.id,
            "name": t.name or "",
            "default_code": t.default_code or "",
            "is_constructible": bool(t.is_constructible),
            "constructible_units": int(t.constructible_units or 0),
            "last_compute": fields.Datetime.to_string(t.constructibility_last_compute)
            if "constructibility_last_compute" in t._fields and t.constructibility_last_compute else "",
        } for t in engines]
        magasin_pieces = [lot_data(l) for l in pieces_to_repair]
        rect_orders_data = [wo_data(w) for w in rect_orders]
        rect_to_dispatch_data = [wo_data(w) for w in rect_to_dispatch]
        rect_pieces_data = [lot_data(l) for l in pieces_to_repair]

        # Annotation pastilles element-level (Augustin 2026-05-03)
        self._annotate_unread(mo_to_plan_data, "engine.refurbish.order")
        self._annotate_unread(wo_to_plan_data, "engine.refurbish.operation")
        self._annotate_unread(demo_wos_data, "engine.refurbish.operation")
        for day in demontage_planning:
            self._annotate_unread(day.get("workorders") or [], "engine.refurbish.operation")
        for day in usinage_planning:
            self._annotate_unread(day.get("workorders") or [], "engine.refurbish.operation")
        self._annotate_unread(magasin_models, "product.template")
        self._annotate_unread(stock_alerts, "product.template")
        self._annotate_unread(magasin_pieces, "stock.lot")
        self._annotate_unread(rect_orders_data, "engine.refurbish.operation")
        self._annotate_unread(rect_to_dispatch_data, "engine.refurbish.operation")
        self._annotate_unread(rect_pieces_data, "stock.lot")
        # assemblage_payload contient deja dossiers + planning_days
        # annotes via _get_assemblage_payload (engine.dossier)

        # Sprint 14.24 Lot 2.3 — alertes ES + Matching centralisees Dir Prod
        es_matching_alerts = self._get_dirprod_es_matching_alerts(limit=10)
        self._annotate_unread(es_matching_alerts, "engine.dossier")

        return {
            "tab": tab,
            "kpis": kpis,
            "chain_steps": chain_steps,
            "mo_to_plan": mo_to_plan_data,
            "wo_to_plan": wo_to_plan_data,
            "demontage_workorders": demo_wos_data,
            "demontage_planning": demontage_planning,
            "magasin": {
                "constructible_models": magasin_models,
                "stock_alerts": stock_alerts,
                # v19.0.38.158.0 (Lot 2 drop chariots) — clé "chariots" retirée.
                "pieces_to_repair": magasin_pieces,
                "rfq_draft": Purchase.search_count([("state", "=", "draft")]),
            },
            "usinage": {
                "orders": rect_orders_data,
                "to_dispatch": rect_to_dispatch_data,
                "pieces": rect_pieces_data,
                "planning": usinage_planning,
            },
            "assemblage": assemblage_payload,
            "es_matching_alerts": es_matching_alerts,
            # v19.0.38.173.0 : dossiers à planifier — activité « À planifier »
            # ouverte (créée au GO client pour MATCHING/GARANTIE).
            "dossiers_to_plan": self.get_dossiers_to_plan(),
            # v19.0.38.205.0 (Inc M) — vue chef transversale OF bloqués (calculée
            # uniquement quand l'onglet est actif : appel gate sur les ops actives).
            "of_bloques": (
                self._get_dirprod_of_bloques() if tab == "of_bloques" else []
            ),
        }

    # ----------------------------------------------------------------
    # Anciens payloads (compat 5 sub-dashboards) — conserves pour les
    # tests legacy + alias dans get_sub_dashboard_payload.
    # ----------------------------------------------------------------

    # ----------------------------------------------------------------
    # Compteurs onglets (badges sur la barre d'onglets)
    # ----------------------------------------------------------------
    @api.model
    def _compute_tab_counts(self):
        Dossier = self.env["engine.dossier"]
        # Augustin 2026-05-03 : tous les etats tout le temps (pas de filtre
        # ACTIVE_STATES). Les dossiers archives (active=False) sont deja
        # exclus par defaut via active_test.
        base_domain = []
        counts = {
            "general": Dossier.search_count(base_domain),
            "matching": 0,
            "es": 0,
            "usinage": 0,
            "garantie": 0,
        }
        # read_group pour eviter N requetes
        groups = Dossier._read_group(
            domain=base_domain,
            groupby=["type_OF"],
            aggregates=["__count"],
        )
        for type_of, count in groups:
            tab_key = {
                "MATCHING": "matching",
                "ES": "es",
                "USINAGE": "usinage",
                "GARANTIE": "garantie",
            }.get(type_of)
            if tab_key:
                counts[tab_key] = count
        return counts

    # ----------------------------------------------------------------
    # KPIs metiers du bandeau
    # ----------------------------------------------------------------
    @api.model
    def _compute_kpis(self, tab, filters):
        Dossier = self.env["engine.dossier"]
        # Augustin 2026-05-03 : on ne masque plus aucun etat sur le dashboard.
        # `active_domain` reste utilise comme nom mais ne contient plus le
        # filtre ACTIVE_STATES.
        domain = self._build_domain(tab, filters)
        active_domain = domain
        total_active = Dossier.search_count(active_domain)

        # delai_status est un compute non-store : on ne peut pas le mettre en
        # domain. On utilise delai_deadline stocke + datetime.now() comme proxy.
        now = fields.Datetime.now()
        warning_threshold = fields.Datetime.add(now, days=7)
        delai_overdue = Dossier.search_count(
            active_domain + [("delai_deadline", "<", now)]
        )
        delai_warning = Dossier.search_count(
            active_domain
            + [("delai_deadline", ">=", now), ("delai_deadline", "<", warning_threshold)]
        )
        delai_on_track = max(total_active - delai_overdue - delai_warning, 0)

        awaiting_go = Dossier.search_count(domain + [("state", "=", "attente_client")])

        # Dossiers livres ces 7 derniers jours
        seven_days_ago = fields.Datetime.subtract(fields.Datetime.now(), days=7)
        delivered_recent = Dossier.search_count(
            domain + [("state", "=", "livre"), ("write_date", ">=", seven_days_ago)]
        )

        return {
            "total_active": total_active,
            "delai_on_track": delai_on_track,
            "delai_warning": delai_warning,
            "delai_overdue": delai_overdue,
            "awaiting_go_client": awaiting_go,
            "delivered_last_7d": delivered_recent,
        }

    # ----------------------------------------------------------------
    # Repartition par macro-etape
    # ----------------------------------------------------------------
    @api.model
    def _compute_stage_buckets(self, tab, filters):
        Dossier = self.env["engine.dossier"]
        # Augustin 2026-05-03 : tous les etats sont buckets, y compris sortie.
        domain = self._build_domain(tab, filters)
        buckets = {
            "valorisation": 0,
            "magasin": 0,
            "rectification": 0,
            "fabrication": 0,
            "sortie": 0,
        }
        groups = Dossier._read_group(
            domain=domain,
            groupby=["state"],
            aggregates=["__count"],
        )
        for state, count in groups:
            bucket = STATE_TO_BUCKET.get(state)
            if bucket and bucket in buckets:
                buckets[bucket] += count
        return buckets

    # ----------------------------------------------------------------
    # Job 2 : Alertes critiques pour la sidebar
    # ----------------------------------------------------------------
    @api.model
    def _get_alerts(self, domain):
        """Retourne les compteurs des alertes critiques affichees en sidebar.

        Chaque alerte porte :
          - id : cle technique pour retrouver le handler cote OWL
          - label : libelle court francais
          - count : nombre d'enregistrements concernes (search_count)
          - severity : 'danger' | 'warning' | 'info'
          - icon : classe Font Awesome utilisee dans le template

        Les alertes 'awaiting_go_7d' et 'workorders_blocked_24h' utilisent
        un seuil temporel relatif a `now()` pour se concentrer sur les cas
        reellement bloquants.

        :param list domain: domaine commun aux dossiers (filtre onglet/pays)
        :rtype: list[dict]
        """
        Dossier = self.env["engine.dossier"]
        Picking = self.env["stock.picking"]
        Purchase = self.env["purchase.order"]
        Workorder = self.env["engine.refurbish.operation"]

        now = fields.Datetime.now()
        seven_days_ago = fields.Datetime.subtract(now, days=7)
        one_day_ago = fields.Datetime.subtract(now, hours=24)
        today = fields.Date.context_today(self)

        # Dossiers en attente GO client depuis plus de 7 jours
        awaiting_go_7d = Dossier.search_count(
            domain
            + [
                ("state", "=", "attente_client"),
                ("write_date", "<=", seven_days_ago),
            ]
        )

        # Pickings en retard (date_deadline depassee, pas encore done)
        pickings_late = Picking.search_count(
            [
                ("state", "in", ["assigned", "confirmed", "waiting"]),
                ("date_deadline", "<", today),
            ]
        )

        # Sprint 14 P0 Phase B (Augustin 2026-04-30) — workflow RFQ natif :
        # "à valider" = state=draft (brouillon, magasin doit éditer + envoyer)
        rfq_to_validate = Purchase.search_count(
            [("state", "=", "draft")]
        )

        # Workorders bloques depuis plus de 24h
        workorders_blocked = Workorder.search_count(
            [
                ("state", "=", "blocked"),
                ("write_date", "<=", one_day_ago),
            ] + self._dashboard_active_mo_domain()
        )

        # v19.0.38.197.0 (Inc M-P1) — alertes COMMERCIALES manquantes (audit) :
        # devis sans reponse depuis > 7j + dossiers livres/a facturer (SO non
        # facturee). Champs natifs (state dossier, sale.order.invoice_status).
        devis_dormant = Dossier.search_count(
            domain + [
                ("state", "in", ["devis", "devis_confirme"]),
                ("write_date", "<=", seven_days_ago),
            ]
        )
        a_facturer = self.env["sale.order"].search_count([
            # v19.0.38.201.0 — sale.order porte `dossier_id` (PAS
            # engine_dossier_id, qui n'existe que sur stock.lot/account.move) :
            # le mauvais nom cassait tout l'onglet Commerce (Invalid field).
            ("dossier_id", "!=", False),
            ("state", "=", "sale"),
            ("invoice_status", "=", "to invoice"),
        ])
        # v19.0.38.199.0 (Inc M-P1) — VISIBILITÉ TRANSVERSALE du backlog verrou
        # (chef / R-Prod / commercial) : nb d'OF dont une op rectif/assembly attend
        # la fourniture magasin (zone vide). Réutilise la worklist magasinier.
        try:
            fourniture_attente = len(self._get_magasin_fournir_zone_cards())
        except Exception:  # noqa: BLE001 — robustesse dashboard
            fourniture_attente = 0

        return [
            {
                "id": "awaiting_go_7d",
                "label": "Diagnostic en attente GO > 7j",
                "count": awaiting_go_7d,
                "severity": "danger",
                "icon": "fa-hourglass-end",
            },
            {
                "id": "pickings_late",
                "label": "Pickings en retard",
                "count": pickings_late,
                "severity": "warning",
                "icon": "fa-truck",
            },
            {
                "id": "rfq_to_validate",
                "label": "RFQ en attente",
                "count": rfq_to_validate,
                "severity": "info",
                "icon": "fa-shopping-cart",
            },
            {
                "id": "workorders_blocked_24h",
                "label": "Workorders bloques > 24h",
                "count": workorders_blocked,
                "severity": "danger",
                "icon": "fa-ban",
            },
            # v19.0.38.197.0 (Inc M-P1) — alertes commerciales (audit).
            {
                "id": "devis_dormant",
                "label": "Devis sans reponse > 7j",
                "count": devis_dormant,
                "severity": "warning",
                "icon": "fa-file-text-o",
            },
            {
                "id": "a_facturer",
                "label": "Livre, a facturer",
                "count": a_facturer,
                "severity": "info",
                "icon": "fa-eur",
            },
            {
                "id": "fourniture_magasin_attente",
                "label": "OF en attente fourniture magasin",
                "count": fourniture_attente,
                "severity": "warning",
                "icon": "fa-dolly",
            },
        ]

    # ----------------------------------------------------------------
    # Job 3 : Cartes dossiers recents
    # ----------------------------------------------------------------
    @api.model
    def _get_recent_dossiers(self, domain, limit=30):
        """Retourne les `limit` derniers dossiers (par sla puis create_date).

        Augustin 2026-05-03 : on ne filtre plus par ACTIVE_STATES — tous les
        etats restent visibles sur le dashboard. Les dossiers archives
        (active=False) sont deja exclus via active_test par defaut.
        """
        return self._serialize_dossier_cards(domain, limit=limit)

    # ----------------------------------------------------------------
    # Helpers
    # ----------------------------------------------------------------
    @api.model
    def _build_domain(self, tab, filters):
        domain = []
        type_of = TAB_TO_TYPE_OF.get(tab)
        if type_of:
            domain.append(("type_OF", "=", type_of))
        # Hooks pour les jobs suivants : country_id, user_id, business_priority...
        if filters.get("country_ids"):
            domain.append(("partner_id.country_id", "in", filters["country_ids"]))
        if filters.get("user_ids"):
            domain.append(("user_id", "in", filters["user_ids"]))
        # v19.0.36.53.0 — domaine natif de la SearchBar Odoo : un seul domaine
        # qui filtre tout le tab d'un coup (KPIs inclus, via ce helper).
        if filters.get("search_domain"):
            domain += filters["search_domain"]
        return domain

    @api.model
    def _get_dashboard_settings(self):
        """Paramètres runtime exposés au front.

        v38.141 : réduit au seul intervalle de polling (auto-refresh). Les délais
        et seuils sont désormais lus côté serveur (engine.delay.config + res.company)
        et paramétrés sur la page Réglages > Délais par type d'OF — plus de drawer.
        """
        polling_min = self.env.company.engine_dashboard_polling_minutes or 10
        return {
            "polling_interval_ms": polling_min * 60 * 1000,
        }

    # ----------------------------------------------------------------
    # Job 4 : Onglet ES + constructibilite
    # ----------------------------------------------------------------
    @api.model
    def get_engine_motor_filter_categories(self):
        """Sprint 14.85 (Augustin 2026-05-06) — retourne les sous-catégories
        directes de la catégorie racine "Moteurs" pour alimenter les chips
        de filtre du dashboard constructibilité.

        Retour : liste de dicts {id, name, count} avec le nombre de moteurs
        recondit présents (active=True) sous chaque sous-catégorie.
        """
        root = self.env.ref(
            "octavize_check_engine.category_engine_motor",
            raise_if_not_found=False,
        )
        if not root:
            return []
        Category = self.env["product.category"]
        # Sous-catégories directes (1 étage en dessous de "Moteurs")
        children = Category.search([("parent_id", "=", root.id)], order="name asc")
        Product = self.env["product.template"]
        result = []
        for cat in children:
            # `child_of` pour comptabiliser même un éventuel sous-niveau futur.
            count = Product.search_count([
                ("is_engine_recondit", "=", True),
                ("active", "=", True),
                ("categ_id", "child_of", cat.id),
            ])
            result.append({
                "id": cat.id,
                "name": cat.name or "",
                "count": count,
            })
        return result

    @api.model
    def get_es_constructibility_data(self, categ_id=None):
        """Retourne le payload constructibilite enrichi pour le dashboard Magasin.

        Pour chaque type de moteur recondit, on retourne :
          - infos stock (qty_available, stock_min/max, ratio, color)
          - constructible_units, is_constructible
          - priority_score (bestseller + urgence)
          - categ_id / categ_name (Sprint 14.85 : filtre par catégorie produit)
          - missing_parts : liste detaillee des composants BOM avec status
            (ok / to_repair / to_order / missing) + emplacement
          - planning : is_planned + planned_date + reason_not_planned
        Trie par priorite descendante (bestseller en premier, puis urgence).

        :param categ_id: optional product.category id. Si fourni, filtre
            uniquement les moteurs dont la categorie est descendante de
            cette categorie (child_of). Sinon retourne tous les moteurs
            sous la racine "Moteurs" (sous-catégories ME/M9/MA/M4/G9).
        """
        Product = self.env["product.template"]
        Production = self.env["engine.refurbish.order"]
        company = self.env.company
        # Sprint 14.85 : remplace les anciens champs uniques par le pool dynamique.
        repaired_pool = company.engine_location_repaired_ids
        to_repair_pool = company.engine_location_to_repair_ids

        # Sprint 14.85 : filtre par sous-catégories de "Moteurs" (les chips
        # frontend) au lieu d'afficher tous les is_engine_recondit. Si un
        # `categ_id` explicite est passe, on filtre dessus. Sinon on prend
        # tous les descendants de la racine "Moteurs".
        domain = [
            ("is_engine_recondit", "=", True),
            ("active", "=", True),
        ]
        if categ_id:
            domain.append(("categ_id", "child_of", categ_id))
        else:
            root = self.env.ref(
                "octavize_check_engine.category_engine_motor",
                raise_if_not_found=False,
            )
            if root:
                domain.append(("categ_id", "child_of", root.id))
        engines = Product.search(domain, order="bestseller_rank asc, name asc")

        result = []
        for tmpl in engines:
            variant = tmpl.product_variant_id
            qty_avail = 0.0
            if variant:
                qty_avail = (
                    company._engine_qty_repaired_for_product(variant)
                    if repaired_pool else variant.qty_available
                )

            stock_max = tmpl.stock_max or 0
            stock_min = tmpl.stock_min or 0
            target = tmpl.target_stock or 0
            denom = stock_max if stock_max > 0 else max(target, 1)
            ratio_pct = int(round((qty_avail / denom) * 100)) if denom > 0 else 0
            color = "green" if ratio_pct >= 100 else "orange" if ratio_pct >= 25 else "red"

            # Priority score : best-seller boost + urgence stock (sous mini)
            priority_score = 0
            if tmpl.is_bestseller:
                priority_score += 100 - (tmpl.bestseller_rank or 99)
            if stock_min > 0 and qty_avail < stock_min:
                priority_score += 50
            if qty_avail == 0:
                priority_score += 30

            # Liste detaillee des pieces (composants BOM)
            missing_parts = self._build_missing_parts_for_engine(tmpl, repaired_pool, to_repair_pool)

            # Planning : MO de reconstruction existe-t-elle ?
            planned_mo = Production.search([
                ("refurbished_product_id", "=", variant.id if variant else 0),
                ("is_reconstruction", "=", True),
                ("state", "in", ["draft", "confirmed", "in_progress"]),
            ], limit=1, order="date_start asc")

            is_planned = bool(planned_mo)
            planned_date = planned_mo.date_start if planned_mo else False
            reason_not_planned = ""
            if not is_planned:
                if not tmpl.is_constructible:
                    reason_not_planned = "Pieces manquantes ou a rectifier"
                elif qty_avail >= stock_min and stock_min > 0:
                    reason_not_planned = "Stock suffisant (>= mini)"
                else:
                    reason_not_planned = "Aucune MO planifiee — a lancer"

            result.append({
                "id": tmpl.id,
                "name": tmpl.name or "",
                "default_code": tmpl.default_code or "",
                # Sprint 14.85 : categ_id / categ_name pour le filtre chips
                "categ_id": tmpl.categ_id.id if tmpl.categ_id else False,
                "categ_name": tmpl.categ_id.name if tmpl.categ_id else "",
                "qty_available": int(qty_avail),
                "stock_min": stock_min,
                "stock_max": stock_max,
                "target_stock": target,
                "ratio_pct": ratio_pct,
                "color": color,
                "constructible_units": tmpl.constructible_units or 0,
                "is_constructible": bool(tmpl.is_constructible),
                "is_bestseller": bool(tmpl.is_bestseller),
                "bestseller_rank": tmpl.bestseller_rank or 0,
                "priority_score": priority_score,
                "missing_parts": missing_parts,
                "missing_parts_count": sum(1 for p in missing_parts if p["status"] != "ok"),
                "is_planned": is_planned,
                "planned_date": str(planned_date) if planned_date else "",
                "planned_mo_id": planned_mo.id if planned_mo else False,
                "planned_mo_name": planned_mo.name if planned_mo else "",
                "reason_not_planned": reason_not_planned,
            })

        # Tri par priority_score descendant
        result.sort(key=lambda x: -x["priority_score"])
        return result

    def _flatten_bom_phantom(self, bom, qty=1.0, parent_kit_name="", result=None, _seen=None, kit_path=None):
        """Deroule recursivement TOUTES les sous-BOMs (phantom + normal) en
        liste plate des feuilles (produits sans sous-BOM).

        Sprint 14.91 (Augustin 2026-05-06) : auparavant la cascade s'arretait
        sur le 1er niveau de BOM normal (ex: Long bloc, Short bloc), affichant
        ces sous-ensembles comme "feuilles" dans le dashboard. Le user veut
        descendre **au plus bas niveau** : on cascade peu importe le type
        de la sous-BOM, et on ne s'arrete que si le produit n'a aucune BOM.

        v19.0.33.0.145 (Augustin 2026-05-26) — préserve la chaîne complète
        des kits parents via `kit_path` (liste de noms BOM). Permet l'outline
        view multi-niveau côté frontend (Long bloc > Short bloc > pièces).

        Retourne [{product, qty, parent_kit, kit_path}, ...] avec
        aggregation. Detecte les boucles via _seen (set d'IDs BOM deja
        parcourues).
        """
        result = result if result is not None else []
        _seen = _seen if _seen is not None else set()
        kit_path = list(kit_path or [])
        if not bom or bom.id in _seen:
            return result
        _seen.add(bom.id)
        BomModel = self.env["engine.bom"]
        for line in bom.bom_line_ids:
            product = line.product_id
            if not product:
                continue
            line_qty = (line.product_qty or 0) * qty
            sub_bom = BomModel._bom_find(products=product).get(product)
            if sub_bom:
                # Cascade quel que soit le type (phantom OU normal).
                # v19.0.33.0.146 (Augustin 2026-05-26) — kit_path utilise
                # le nom du PRODUIT EXPLOSÉ (= le kit phantom dans lequel
                # on entre, ex: "Kit Short bloc Porsche M97.01") au lieu
                # du parent BOM (= "Moteur M97.01"). Aligne l'outline view
                # sur "Aperçu des nomenclatures" Odoo natif.
                next_kit_name = product.display_name or product.name or ""
                next_path = list(kit_path)
                if next_kit_name:
                    next_path.append(next_kit_name)
                self._flatten_bom_phantom(
                    sub_bom, qty=line_qty,
                    parent_kit_name=next_kit_name,
                    result=result, _seen=_seen,
                    kit_path=next_path,
                )
            else:
                # Produit feuille (pas de BOM associee) → composant final.
                result.append({
                    "product": product,
                    "qty": line_qty,
                    "parent_kit": parent_kit_name or "",
                    "kit_path": list(kit_path),
                })
        return result

    def _build_missing_parts_for_engine(self, tmpl, ready_loc, to_repair_loc):
        """Pour un moteur tmpl, retourne la liste PLATE des composants BOM avec status.

        Deroule recursivement les BOM phantom (Kits) via _flatten_bom_phantom
        pour avoir la liste REELLE des pieces (pas juste les Kits intermediaires).

        Status par piece :
          - 'ok' : qty_available >= qty_required
          - 'to_repair' : lots avec pending_operations couvrent le manque
          - 'to_order' : commande fournisseur en cours
          - 'missing' : ni stock ni commande
        """
        Lot = self.env["stock.lot"]
        Purchase = self.env["purchase.order.line"]
        BomModel = self.env["engine.bom"]
        Quant = self.env["stock.quant"]

        variant = tmpl.product_variant_id
        if not variant:
            return []
        bom = BomModel._bom_find(variant).get(variant)
        if not bom or not bom.bom_line_ids:
            return []

        # Deroule les BOM phantom recursivement (manuellement, plus fiable que _explode)
        flat_lines = self._flatten_bom_phantom(bom, qty=1.0)

        # Aggrege par product_id (un produit peut apparaitre plusieurs fois)
        agg = {}
        for entry in flat_lines:
            product = entry["product"]
            qty = entry["qty"]
            if product.id not in agg:
                agg[product.id] = {"product": product, "qty_required": 0.0, "parent_kit": entry["parent_kit"]}
            agg[product.id]["qty_required"] += qty

        result = []
        for entry in agg.values():
            product = entry["product"]
            qty_required = entry["qty_required"]
            qty_available = product.qty_available

            # Commande fournisseur en cours pour ce produit
            qty_in_purchase = 0.0
            try:
                purchase_lines = Purchase.search([
                    ("product_id", "=", product.id),
                    ("state", "in", ["purchase", "done"]),
                ])
                qty_in_purchase = sum(
                    max(pl.product_qty - (pl.qty_received or 0), 0)
                    for pl in purchase_lines
                )
            except Exception:  # noqa: BLE001
                qty_in_purchase = 0.0

            # Lots a reparer pour ce produit.
            # v19.0.35.0.30 (Augustin 2026-05-27) — Remplace
            # pending_operation_count (field dropé v3.24-n) par repair_state.
            # Cf stock_lot.py:148 : suivi des opérations en attente passe
            # désormais par mrp.workorder.is_rectif_workorder + repair_state.
            qty_to_repair = float(self.env["stock.lot"].search_count([
                ("product_id", "=", product.id),
                ("repair_state", "in", ("to_repair",)),
            ]))

            # Status global
            if qty_available >= qty_required:
                status = "ok"
            elif qty_to_repair > 0 and (qty_available + qty_to_repair) >= qty_required:
                status = "to_repair"
            elif qty_in_purchase > 0:
                status = "to_order"
            elif qty_to_repair > 0 or qty_available > 0:
                status = "to_repair"
            else:
                status = "missing"

            # Emplacement principal du stock
            location_name = ""
            if qty_available > 0:
                quants = Quant.search([
                    ("product_id", "=", product.id),
                    ("quantity", ">", 0),
                ], limit=1)
                if quants:
                    location_name = quants.location_id.complete_name or ""

            result.append({
                "product_id": product.id,
                "product_name": product.display_name or product.name,
                "default_code": product.default_code or "",
                "parent_kit": entry["parent_kit"],
                "qty_required": qty_required,
                "qty_available": qty_available,
                "qty_in_purchase": qty_in_purchase,
                "qty_to_repair": qty_to_repair,
                "qty_missing": max(qty_required - qty_available - qty_to_repair - qty_in_purchase, 0),
                "status": status,
                "location_name": location_name,
            })
        # Tri : missing d'abord (urgence), puis to_order, to_repair, ok
        status_order = {"missing": 0, "to_order": 1, "to_repair": 2, "ok": 3}
        result.sort(key=lambda x: (status_order.get(x["status"], 9), x["product_name"]))
        return result

    @api.model
    def create_rfq_for_supplier(self, supplier_id, product_ids):
        """Cree un purchase.order draft pour un fournisseur avec ses pieces.

        Appele depuis le bouton "Creer RFQ" du modal montabilite.
        """
        if not supplier_id or not product_ids:
            return False
        Po = self.env["purchase.order"]
        Pol = self.env["purchase.order.line"]

        po = Po.create({
            "partner_id": supplier_id,
            "origin": "Dashboard Magasin - calcul montabilite",
        })
        for pid in product_ids:
            product = self.env["product.product"].browse(pid)
            if not product.exists():
                continue
            seller = product.seller_ids.filtered(lambda s: s.partner_id.id == supplier_id)[:1]
            price = seller.price if seller else (product.standard_price or 0.0)
            Pol.create({
                "order_id": po.id,
                "product_id": pid,
                "product_qty": 1.0,
                "product_uom_id": product.uom_po_id.id or product.uom_id.id,
                "price_unit": price,
                "name": product.display_name or product.name,
                "date_planned": fields.Datetime.now(),
            })
        return {
            "type": "ir.actions.act_window",
            "res_model": "purchase.order",
            "res_id": po.id,
            "views": [[False, "form"]],
            "target": "current",
        }

    @api.model
    def calculate_montability_full_report(self):
        """Bouton "Calculer la montabilite des moteurs".

        Force le recalcul complet et retourne un rapport detaille agrege :
          - Par moteur : etat constructibilite + pieces a traiter
          - Pieces a commander (groupees par fournisseur, recommandation RFQ)
          - Pieces a reparer (lots avec pending_operations)
          - Pieces OK
          - Total estime delais et coups
        """
        # Force recalcul des computeds
        Product = self.env["product.template"]
        Product._cron_precompute_constructibility()

        # Recupere le payload constructibility detaille
        constructibility = self.get_es_constructibility_data()

        # Aggrege transverse : pieces a commander par fournisseur
        suppliers_aggregate = {}
        repairs_to_launch = []
        ok_summary = []

        for motor in constructibility:
            for part in motor["missing_parts"]:
                if part["status"] == "missing" or part["status"] == "to_order":
                    # Cherche fournisseur principal
                    product = self.env["product.product"].browse(part["product_id"])
                    seller = product.seller_ids[:1] if product.seller_ids else None
                    supplier_name = seller.partner_id.name if seller else "(Sans fournisseur)"
                    supplier_id = seller.partner_id.id if seller else 0
                    key = (supplier_id, supplier_name)
                    if key not in suppliers_aggregate:
                        suppliers_aggregate[key] = {
                            "supplier_id": supplier_id,
                            "supplier_name": supplier_name,
                            "products": [],
                            "total_qty": 0,
                        }
                    suppliers_aggregate[key]["products"].append({
                        "product_id": part["product_id"],
                        "product_name": part["product_name"],
                        "qty_to_order": part["qty_missing"],
                        "for_motor": motor["name"],
                    })
                    suppliers_aggregate[key]["total_qty"] += part["qty_missing"]
                elif part["status"] == "to_repair":
                    repairs_to_launch.append({
                        "product_id": part["product_id"],
                        "product_name": part["product_name"],
                        "qty_to_repair": part["qty_to_repair"],
                        "for_motor": motor["name"],
                    })
                elif part["status"] == "ok":
                    ok_summary.append({
                        "product_name": part["product_name"],
                        "qty_available": part["qty_available"],
                        "for_motor": motor["name"],
                    })

        return {
            "generated_at": fields.Datetime.now().isoformat(),
            "motors": constructibility,
            "summary": {
                "total_motors": len(constructibility),
                "constructible": sum(1 for m in constructibility if m["is_constructible"]),
                "blocked": sum(1 for m in constructibility if not m["is_constructible"]),
                "total_units_assemblable": sum(m["constructible_units"] for m in constructibility),
            },
            "suppliers_to_order": list(suppliers_aggregate.values()),
            "repairs_to_launch": repairs_to_launch,
            "ok_count": len(ok_summary),
        }

    # ----------------------------------------------------------------
    # Sprint 5 finitions — Modale detail pieces (clic compteur carte)
    # ----------------------------------------------------------------
    @api.model
    def get_pieces_detail(self, dossier_id, status):
        """Retourne la liste des pieces d'un dossier filtree par status.

        :param int dossier_id: id engine.dossier
        :param str status: 'to_order' | 'to_repair' | 'ready'
        :rtype: list[dict] avec product_id, product_name, qty, supplier_name, lead_days

        Implementation squelette : on s'appuie sur engine.dossier.piece_ids
        (stock.lot) si present, sinon retourne []. La logique BOM/stock fine
        sera enrichie ulterieurement (Plan 06 Job magasin).
        """
        dossier = self.env["engine.dossier"].browse(dossier_id)
        if not dossier.exists():
            return []
        pieces = []
        try:
            piece_lots = getattr(dossier, "piece_ids", False) or self.env["stock.lot"]
        except Exception:  # noqa: BLE001
            return []

        # Mapping statut interne piece -> bucket carte
        status_map = {
            "to_order":  ("to_order", "to_purchase", "missing"),
            "to_repair": ("to_repair", "in_repair", "rectification"),
            "ready":     ("repaired", "ready", "ok"),
        }
        targets = status_map.get(status, ())
        for lot in piece_lots:
            piece_state = getattr(lot, "state", None) or getattr(lot, "magasin_state", None)
            if targets and piece_state and piece_state not in targets:
                continue
            product = lot.product_id
            supplier = product.seller_ids[:1] if product else False
            pieces.append({
                "lot_id": lot.id,
                "product_id": product.id if product else 0,
                "product_name": (product.display_name or product.name or "") if product else "",
                "product_code": (product.default_code or "") if product else "",
                "qty": int(getattr(lot, "product_qty", 0) or 1),
                "supplier_name": supplier.partner_id.display_name if supplier else "",
                "lead_days": int(supplier.delay or 0) if supplier else 0,
            })
        return pieces

    @api.model
    def create_rfq_for_piece(self, dossier_id, product_id):
        """Cree une purchase.order draft pre-remplie pour un product donne.

        Retourne {ok: bool, action: dict} vers le RFQ cree pour l'ouvrir.
        """
        if not product_id:
            return {"ok": False, "error": "Produit invalide"}
        Product = self.env["product.product"].browse(product_id)
        if not Product.exists():
            return {"ok": False, "error": "Produit introuvable"}

        dossier = self.env["engine.dossier"].browse(dossier_id)
        partner = False
        if Product.seller_ids:
            partner = Product.seller_ids[:1].partner_id
        if not partner:
            return {"ok": False, "error": "Aucun fournisseur configure pour ce produit"}

        po_vals = {
            "partner_id": partner.id,
            "order_line": [(0, 0, {
                "product_id": Product.id,
                "name": Product.display_name or Product.name or "",
                "product_qty": 1.0,
                "product_uom": Product.uom_po_id.id or Product.uom_id.id,
                "price_unit": Product.standard_price or 0.0,
                "date_planned": fields.Datetime.now(),
            })],
        }
        if dossier.exists():
            po_vals["origin"] = dossier.name or dossier.ref or ""
            if "dossier_id" in self.env["purchase.order"]._fields:
                po_vals["dossier_id"] = dossier.id

        po = self.env["purchase.order"].sudo().create(po_vals)
        return {
            "ok": True,
            "purchase_id": po.id,
            "action": {
                "type": "ir.actions.act_window",
                "name": "RFQ",
                "res_model": "purchase.order",
                "res_id": po.id,
                "view_mode": "form",
                "views": [[False, "form"]],
                "target": "current",
            },
        }

    @api.model
    def set_engine_stock_thresholds(self, product_tmpl_id, stock_min, stock_max, target_stock=None):
        """Met a jour les seuils stock_min / stock_max / target_stock d'une serie."""
        tmpl = self.env["product.template"].browse(product_tmpl_id)
        if not tmpl.exists():
            return False
        vals = {
            "stock_min": int(stock_min or 0),
            "stock_max": int(stock_max or 0),
        }
        if target_stock is not None:
            vals["target_stock"] = int(target_stock or 0)
        tmpl.write(vals)
        return True

    @api.model
    def open_reconstruction_wizard(self, product_tmpl_id=None):
        """Ouvre le wizard engine.reconstruction.wizard si disponible.

        Retourne un dict ir.actions.act_window. Si le wizard n'est pas
        encore installe (Plan 06 Job 3 non merge), retourne une action
        de fallback vers la liste des MO de reconstruction.
        """
        if "engine.reconstruction.wizard" in self.env:
            ctx = {}
            if product_tmpl_id:
                ctx["default_product_tmpl_id"] = product_tmpl_id
            return {
                "type": "ir.actions.act_window",
                "name": "Lancer reconstruction",
                "res_model": "engine.reconstruction.wizard",
                "view_mode": "form",
                "views": [[False, "form"]],
                "target": "new",
                "context": ctx,
            }
        return {
            "type": "ir.actions.act_window",
            "name": "MO en cours",
            "res_model": "engine.refurbish.order",
            "view_mode": "list,form",
            "views": [[False, "list"], [False, "form"]],
            "domain": [("is_reconstruction", "=", True), ("state", "not in", ["done", "cancel"])],
            "target": "current",
        }

    # ----------------------------------------------------------------
    # Job 5 : Onglets Usinage + Garantie (sidebar par pays / couverture)
    # ----------------------------------------------------------------
    @api.model
    def get_country_sidebar(self, tab):
        """Liste pays présents sur l'ensemble des dossiers (cross-tab) + count
        spécifique au tab demandé.

        v3.11.10 (2026-05-09) : retours client — afficher TOUS les pays connus
        même quand le tab demandé a 0 dossier (ex: ES vide doit montrer
        Allemagne si Allemagne existe sur Matching, avec count=0).
        """
        type_of = TAB_TO_TYPE_OF.get(tab)
        Dossier = self.env["engine.dossier"]

        # 1. Tous les pays présents (cross-tab)
        all_groups = Dossier._read_group(
            domain=[],
            groupby=["partner_id.country_id"],
            aggregates=["__count"],
        )
        all_countries = {}
        for country, _cnt in all_groups:
            cid = country.id if country else 0
            all_countries[cid] = country  # recordset (peut être False)

        # 2. Compteurs pour le tab demandé
        tab_counts = {}
        total = 0
        if type_of:
            tab_groups = Dossier._read_group(
                domain=[("type_OF", "=", type_of)],
                groupby=["partner_id.country_id"],
                aggregates=["__count"],
            )
            for country, cnt in tab_groups:
                cid = country.id if country else 0
                tab_counts[cid] = cnt
                total += cnt

        result = []
        for cid, country in all_countries.items():
            result.append({
                "id": cid,
                "name": country.name if country else "Sans pays",
                "code": country.code if country else "",
                "count": tab_counts.get(cid, 0),
            })
        result.sort(key=lambda r: (-r["count"], r["name"]))
        return {"countries": result, "total": total}

    @api.model
    def get_usinage_dossiers(self, motor_template_id=None, country_filter=None,
                             limit=40, user_filter=None, search_domain=None):
        """Cartes USINAGE filtrables par modèle moteur + pays + conseiller.

        v3.11.12 (2026-05-09) : ajout `motor_template_id` (sidebar = modèles moteur).
        """
        domain = [("type_OF", "=", "USINAGE")]
        if search_domain:
            domain += search_domain
        if motor_template_id:
            domain.append(("motor_serie_id", "=", motor_template_id))
        if country_filter:
            domain.append(("partner_id.country_id", "in", country_filter))
        if user_filter:
            domain.append(("user_id", "in", user_filter))
        return self._serialize_dossier_cards(domain, limit=limit)

    @api.model
    def get_garantie_dossiers(self, motor_template_id=None, country_filter=None,
                              coverage_filter=None, limit=40, user_filter=None,
                              search_domain=None):
        """Cartes GARANTIE filtrables par modèle moteur + pays + couverture + conseiller.

        v3.11.12 (2026-05-09) : ajout `motor_template_id` (sidebar = modèles moteur).
        """
        domain = [("type_OF", "=", "GARANTIE")]
        if search_domain:
            domain += search_domain
        if motor_template_id:
            domain.append(("motor_serie_id", "=", motor_template_id))
        if country_filter:
            domain.append(("partner_id.country_id", "in", country_filter))
        if coverage_filter:
            if coverage_filter == "pending":
                domain.append(("warranty_coverage", "=", False))
            else:
                domain.append(("warranty_coverage", "=", coverage_filter))
        if user_filter:
            domain.append(("user_id", "in", user_filter))
        return self._serialize_dossier_cards(domain, limit=limit, with_coverage=True)

    @api.model
    def get_matching_dossiers(self, motor_template_id=None, country_filter=None,
                              limit=40, user_filter=None, search_domain=None):
        """Cartes onglet Matching filtrables par modèle moteur + pays + conseiller.

        v3.11.9 (2026-05-08) : `country_filter` réintégré aux côtés de
        `motor_template_id` — la sidebar Matching expose les 2 filtres.
        """
        domain = [("type_OF", "=", "MATCHING")]
        if search_domain:
            domain += search_domain
        if motor_template_id:
            domain.append(("motor_serie_id", "=", motor_template_id))
        if country_filter:
            domain.append(("partner_id.country_id", "in", country_filter))
        if user_filter:
            domain.append(("user_id", "in", user_filter))
        return self._serialize_dossier_cards(domain, limit=limit)

    @api.model
    def get_dossiers_to_plan(self):
        """Liste des dossiers à planifier par le dir prod.

        v19.0.38.173.0 (Augustin 2026-06-09) — SOURCE UNIQUE = l'activité
        « À planifier » ouverte (has_open_planification_activity). Identique au
        critère du bouton « Revoir la timeline (dir. prod.) » sur la fiche →
        carte R-prod et bouton TOUJOURS cohérents. L'activité est créée au GO
        client pour MATCHING/GARANTIE et à la réception pour USINAGE/ES, puis
        fermée à la validation de la planif → la carte disparaît au même moment
        que le bouton.

        Avant : filtre par états précoces (prise_en_charge/reception_faite/
        demontage_planifie) → la carte disparaissait dès que le dossier
        avançait (ex. attente_client) alors que l'activité restait ouverte
        (bouton visible, carte absente — le bug remonté).
        """
        Dossier = self.env["engine.dossier"]
        # v19.0.38.173.0 — recherche RELATIONNELLE sur activity_ids.summary
        # (et non le champ calculé has_open_planification_activity en domaine :
        # son search method n'est pas appliqué par l'ORM pour ce champ non
        # stocké → renvoyait TOUS les dossiers). Même prédicat que le bouton
        # (qui lui lit le compute, fiable), donc carte == bouton.
        domain = [
            ("activity_ids.summary", "=like", "À planifier%"),
            ("active", "=", True),
            ("state", "not in", ("livre", "archive", "refuse")),
        ]
        dossiers = Dossier.search(domain, order="state_entered_at desc, create_date desc")

        result = []
        for d in dossiers:
            # v3.25-w : drop missing_count / total_dates (basés sur l'ancien
            # check planning.slot retiré). On expose le nombre de WO/slots
            # liés au dossier pour rester informatif côté UI.
            slot_count = self.env["planning.slot"].search_count([
                ("engine_dossier_id", "=", d.id),
            ])
            result.append({
                "id": d.id,
                "name": d.name or "",
                "ref": d.ref or "",
                "type_OF": d.type_OF or "",
                # v19.0.39.x — code flux (bordure gauche carte « à planifier »).
                "flow": (d.type_OF or "").lower(),
                "state": d.state or "",
                "state_label": dict(Dossier._fields["state"]._description_selection(self.env)).get(d.state, ""),
                "partner_name": d.partner_id.display_name or "",
                "motor_name": d.motor_serie_id.name if d.motor_serie_id else "",
                "slot_count": slot_count,
                "create_date": fields.Datetime.to_string(d.create_date) if d.create_date else "",
                "is_blocked": bool(d.is_blocked),
            })
        return result


    @api.model
    def get_engine_motor_sidebar(self, tab):
        """v3.11.8 : sidebar 'Modèles moteur' (sans niveau de stock).

        v3.11.9 (2026-05-08) : `name` brut (pas `display_name`) pour ne pas
        afficher la référence `[default_code]` devant le nom + ajout du
        bloc `countries` pour permettre le filtre Pays sur le même tab.

        Retourne `{items, total, countries: [...]}`.
        """
        type_of = TAB_TO_TYPE_OF.get(tab)
        Tmpl = self.env["product.template"]
        templates = Tmpl.search(
            [("is_engine_recondit", "=", True), ("active", "=", True)],
            order="name asc",
        )
        Dossier = self.env["engine.dossier"]
        base_domain = []
        if type_of:
            base_domain.append(("type_OF", "=", type_of))

        # Comptes par modèle moteur
        motor_groups = Dossier._read_group(
            domain=base_domain,
            groupby=["motor_serie_id"],
            aggregates=["__count"],
        )
        motor_counts = {}
        total = 0
        for tmpl, cnt in motor_groups:
            total += cnt
            if tmpl:
                motor_counts[tmpl.id] = cnt
        items = []
        for t in templates:
            items.append({
                "id": t.id,
                "name": t.name or "",  # v3.11.9 : pas de [REF] préfixe
                "code": t.default_code or "",
                "count": motor_counts.get(t.id, 0),
            })
        items.sort(key=lambda r: (-r["count"], r["name"]))

        # Comptes par pays — v3.11.10 : cross-tab (tous pays présents sur les
        # dossiers, peu importe le type_OF) + count restreint au tab courant.
        all_country_groups = Dossier._read_group(
            domain=[],
            groupby=["partner_id.country_id"],
            aggregates=["__count"],
        )
        tab_country_groups = Dossier._read_group(
            domain=base_domain,
            groupby=["partner_id.country_id"],
            aggregates=["__count"],
        )
        tab_country_counts = {
            (c.id if c else 0): cnt for c, cnt in tab_country_groups
        }
        countries = []
        for country, _global_count in all_country_groups:
            cid = country.id if country else 0
            countries.append({
                "id": cid,
                "name": country.name if country else "Sans pays",
                "code": country.code if country else "",
                "count": tab_country_counts.get(cid, 0),
            })
        countries.sort(key=lambda r: (-r["count"], r["name"]))

        return {"items": items, "total": total, "countries": countries}

    @api.model
    def get_es_dossiers(self, motor_template_id=None, country_filter=None,
                        limit=40, user_filter=None, search_domain=None):
        """Cartes onglet ES filtrables par type de moteur + pays + conseiller.

        v3.11.9 (2026-05-09) : ajout `country_filter` (la sidebar ES expose
        les modèles ES + un bloc Pays).
        """
        domain = [("type_OF", "=", "ES")]
        if search_domain:
            domain += search_domain
        if motor_template_id:
            domain.append(("motor_serie_id", "=", motor_template_id))
        if country_filter:
            domain.append(("partner_id.country_id", "in", country_filter))
        if user_filter:
            domain.append(("user_id", "in", user_filter))
        return self._serialize_dossier_cards(domain, limit=limit)

    @api.model
    def _serialize_dossier_cards(self, domain, limit=40, with_coverage=False):
        """Helper commun de serialisation de cartes dossier (Jobs 4-5)."""
        Dossier = self.env["engine.dossier"]
        # v19.0.36.44.0 (Augustin 2026-05-30) : tri par récence décroissante
        # (le dossier le plus récent en premier). Avant : delai_deadline asc
        # (priorité SLA) — remplacé sur demande client. id desc départage les
        # dossiers créés dans la même seconde (batch de smoke / import).
        records = Dossier.search(domain, order="create_date desc, id desc", limit=limit)
        state_labels = dict(Dossier._fields["state"]._description_selection(self.env))
        type_labels = dict(Dossier._fields["type_OF"]._description_selection(self.env))
        coverage_labels = dict(Dossier._fields["warranty_coverage"]._description_selection(self.env))
        result = []
        for rec in records:
            # Sprint 14.89 (Augustin 2026-05-06) : pays = celui du client
            # principal (engine.dossier.partner_id), pas l'adresse de
            # livraison qui est souvent vide.
            country = rec.partner_id.country_id
            card = {
                "id": rec.id,
                "name": rec.name or "",
                "ref": rec.ref or "",
                "partner_name": rec.partner_id.display_name or "",
                "country_name": country.name if country else "",
                "country_code": country.code if country else "",
                # v19.0.36.46.0 — drapeau pays (image_url natif res.country,
                # gère FLAG_MAPPING + NO_FLAG_COUNTRIES) + vendeur référent
                # (user_id du dossier) pour les cartes minimales.
                "country_flag_url": country.image_url or "" if country else "",
                "user_name": rec.user_id.name or "" if rec.user_id else "",
                "motor_serie": rec.motor_serie_id.display_name or "",
                "type_OF": rec.type_OF or "",
                "type_OF_label": type_labels.get(rec.type_OF, ""),
                # v19.0.39.x — code flux (lower) pour la bordure gauche de flux
                # (cohérent avec les cartes d'opération). La carte commerce porte
                # déjà l'accent flux via type-*::before ; flow reste exposé pour
                # uniformité (et usage éventuel d'une classe flow-*).
                "flow": (rec.type_OF or "").lower(),
                "state": rec.state or "",
                "state_label": state_labels.get(rec.state, ""),
                "delai_jours_restants": rec.delai_jours_restants,
                "delai_status": rec.delai_status or "",
                "days_at_state": rec.days_at_state or 0,
                "business_priority": rec.business_priority or "",
                # v3.11.2 (2026-05-08) : flag bloqué pour triangle rouge cards.
                "is_blocked": bool(rec.is_blocked),
                "block_reason": rec.block_reason or "",
                # v3.12.34 (2026-05-10) : drop date_livraison_planned legacy.
                "date_livraison_planned": "",
            }
            if with_coverage:
                card["warranty_coverage"] = rec.warranty_coverage or "pending"
                card["warranty_coverage_label"] = coverage_labels.get(
                    rec.warranty_coverage, "En attente de decision"
                )
            result.append(card)
        # Annotation pastilles element-level (Augustin 2026-05-03)
        self._annotate_unread(result, "engine.dossier")
        return result

    # ----------------------------------------------------------------
    # Job 6 : Recherche globale + scan barcode
    # ----------------------------------------------------------------
    @api.model
    def search_global(self, query, limit=10):
        """Autocomplete multi-modele (dossier / motor / partner / serie / modele).

        v3.11.7 (2026-05-08) : remplacé `_name_search` (qui retourne un domain
        en Odoo 19 et non plus une liste d'ids) par `search` direct sur les
        champs textuels. Le bug rendait la barre de recherche du header muette.
        """
        if not query or len(query.strip()) < 2:
            return []
        q = query.strip()
        results = []

        Dossier = self.env["engine.dossier"]
        dossiers = Dossier.search(
            ["|", ("name", "ilike", q), ("ref", "ilike", q)], limit=limit,
        )
        for rec in dossiers:
            results.append({
                "model": "engine.dossier",
                "id": rec.id,
                "name": rec.name or rec.ref or "",
                "subtitle": rec.partner_id.display_name or "",
                "category": "Dossier",
                "icon": "fa-folder-open",
            })

        Motor = self.env["stock.lot"]
        motors = Motor.search(
            ["|", ("name", "ilike", q), ("ref", "ilike", q)], limit=limit,
        )
        for rec in motors:
            results.append({
                "model": "stock.lot",
                "id": rec.id,
                "name": rec.display_name or "",
                "subtitle": rec.ref or "",
                "category": "Moteur",
                "icon": "fa-cog",
            })

        Partner = self.env["res.partner"]
        partners = Partner.search(
            [("is_company", "=", True), ("name", "ilike", q)], limit=limit,
        )
        for rec in partners:
            results.append({
                "model": "res.partner",
                "id": rec.id,
                "name": rec.display_name or "",
                "subtitle": (rec.country_id.name or "") if rec.country_id else "",
                "category": "Client",
                "icon": "fa-user-o",
            })

        # v3.11.7 : ajout templates moteur (séries/modèles) — utile en démo
        # quand il n'y a pas encore de dossier/motor instancié.
        Tmpl = self.env["product.template"]
        tmpls = Tmpl.search(
            [("is_engine_motor", "=", True), ("name", "ilike", q)], limit=limit,
        ) if "is_engine_motor" in Tmpl._fields else Tmpl.search(
            [("name", "ilike", q)], limit=limit,
        )
        for rec in tmpls:
            results.append({
                "model": "product.template",
                "id": rec.id,
                "name": rec.display_name or "",
                "subtitle": (rec.default_code or ""),
                "category": "Modèle moteur",
                "icon": "fa-cogs",
            })

        return results[:limit * 4]

    @api.model
    def resolve_barcode(self, barcode):
        """Dispatcher de scan UNIQUE du dashboard (Inc 4, v19.0.38.178.0).

        Résout un code-barres et renvoie l'action de navigation vers le BON
        écran + un libellé lisible. Ordre de résolution (le 1ᵉʳ qui matche gagne) :
          1. Moteur (stock.lot.name == VIN, motor_model_id) → l'écran courant du
             flux (réception / OF / livraison) via _get_active_operation_action,
             sinon la fiche OF carrier, sinon le dossier, sinon le lot.
          2. OF (engine.refurbish.order.name, ex REF/2026/0018) → la fiche OF.
          3. Sous-ensemble sérié (stock.lot, BL/CU/VL/IM/PI ou autre) → son sous-OF
             de rectif actif, sinon sa fiche lot.
          4. Pièce magasin (product.barcode ou default_code) → la fiche produit.

        Le scan AMÈNE au bon endroit ; il ne démarre/termine PAS un WO à l'aveugle
        (les effets métier — décompose, finish+CQ — se déclenchent sur la fiche OF,
        avec contexte, pour un comportement déterministe et sûr pour les novices).
        Retourne {model, id, action, label} ou {error}.

        v19.0.38.178.0 (Inc 4) — réécrit : branche chariot (CHM-, stock.package
        supprimé v38.160) RETIRÉE ; navigation enrichie (OF/sous-OF/pièce) ; libellé.
        """
        if not barcode:
            return {"error": "Code-barres vide"}
        bc = barcode.strip()
        # v19.0.38.204.0 (Scan) — TRAÇABILITÉ ACTEUR : la douchette HID est un
        # clavier anonyme → le « qui » = l'utilisateur Odoo loggé sur le poste
        # (consigne ops : 1 user dédié par poste fixe réception/magasin). Log léger
        # pour l'audit, sans nouveau champ ni migration.
        _logger.info(
            "[SCAN] user=%s (id=%s) barcode=%s",
            self.env.user.name, self.env.user.id, bc,
        )
        Lot = self.env["stock.lot"]
        Order = self.env["engine.refurbish.order"]

        # 1) Moteur (VIN) → écran courant du flux.
        motor = Lot.search(
            [("name", "=", bc), ("motor_model_id", "!=", False)], limit=1
        )
        if motor:
            dossier = motor.dossier_ids.filtered(
                lambda d: d.state not in ("livre", "archive", "refuse")
            )[:1]
            action = motor._get_active_operation_action()
            if not action:
                # Pas d'écran de flux actif (devis/accueil/terminé) : fiche OF
                # carrier si elle existe, sinon dossier, sinon le lot.
                carrier = Order.search([
                    ("lot_id", "=", motor.id),
                    ("parent_refurbish_order_id", "=", False),
                    ("state", "not in", ("cancel",)),
                ], order="create_date desc", limit=1)
                if carrier:
                    action = carrier.action_open_barcode_client_action()
                elif dossier:
                    action = dossier.get_formview_action()
                else:
                    action = self._scan_form_action("stock.lot", motor.id)
            label = "Moteur %s" % (motor.name or "")
            if dossier:
                label += " — %s" % (dossier.name or dossier.display_name or "")
                if dossier.state:
                    label += " (%s)" % self._scan_state_label(dossier)
            return {"model": "stock.lot", "id": motor.id, "action": action, "label": label}

        # 2) Référence d'OF (carrier ou sous-OF).
        order = Order.search([("name", "=", bc)], limit=1)
        if order:
            return {
                "model": "engine.refurbish.order", "id": order.id,
                "action": order.action_open_barcode_client_action(),
                "label": "OF %s" % (order.name or ""),
            }

        # 3) Sous-ensemble sérié (culasse/bloc/vilo… BL/CU/VL/IM/PI) → son sous-OF.
        # Le sous-OF n'a PAS de lot_id (laissé vide à la création) : on résout via
        # l'estampille de l'OF producteur (stock.lot.engine_refurbish_order_id),
        # sinon via le dossier + le produit du sous-ensemble.
        lot = Lot.search([("name", "=", bc), ("motor_model_id", "=", False)], limit=1)
        if lot:
            suborder = lot.engine_refurbish_order_id
            if not (suborder and suborder.state not in ("done", "cancel")):
                dossier = lot.engine_dossier_id or lot.dossier_ids[:1]
                if dossier:
                    suborder = dossier.production_ids.filtered(
                        lambda o, p=lot.product_id: o.refurbished_product_id == p
                        and o.state not in ("done", "cancel")
                    )[:1]
            if suborder:
                return {
                    "model": "engine.refurbish.order", "id": suborder.id,
                    "action": suborder.action_open_barcode_client_action(),
                    "label": "Pièce %s — sous-OF %s" % (lot.name or "", suborder.name or ""),
                }
            return {
                "model": "stock.lot", "id": lot.id,
                "action": self._scan_form_action("stock.lot", lot.id),
                "label": "Pièce %s" % (lot.name or ""),
            }

        # 4) Pièce magasin (produit par code-barres natif ou référence interne).
        product = self.env["product.product"].search(
            ["|", ("barcode", "=", bc), ("default_code", "=", bc)], limit=1
        )
        if product:
            return {
                "model": "product.product", "id": product.id,
                "action": self._scan_form_action("product.product", product.id),
                "label": "Article %s" % (product.display_name or ""),
            }

        return {"error": "Code-barres non reconnu : " + bc}

    def _scan_form_action(self, model, res_id):
        return {
            "type": "ir.actions.act_window",
            "res_model": model,
            "res_id": res_id,
            "view_mode": "form",
            "views": [[False, "form"]],
            "target": "current",
        }

    def _scan_state_label(self, dossier):
        """Libellé court de l'état du dossier (label du champ selection)."""
        sel = dict(
            self.env["engine.dossier"].fields_get(["state"])["state"]["selection"]
        )
        return sel.get(dossier.state, dossier.state or "")

    # ----------------------------------------------------------------
    # Job 7 : Drawer Settings — preferences utilisateur (JSON)
    # ----------------------------------------------------------------
    @api.model
    def get_user_dashboard_preferences(self):
        """Lit le JSON de preferences de l'utilisateur courant."""
        user = self.env.user
        raw = user.engine_dashboard_preferences or "{}"
        try:
            return json.loads(raw)
        except (ValueError, TypeError):
            _logger.warning("Preferences dashboard JSON invalides pour user %s", user.id)
            return {}

    @api.model
    def set_user_dashboard_preferences(self, prefs):
        """Persiste le dict de preferences en JSON sur l'utilisateur courant."""
        if not isinstance(prefs, dict):
            return False
        try:
            payload = json.dumps(prefs)
        except (TypeError, ValueError):
            return False
        self.env.user.sudo().write({"engine_dashboard_preferences": payload})
        return True

    # v38.141 : set_company_dashboard_settings supprimé (le drawer dashboard
    # n'existe plus ; les réglages sont édités sur la page Réglages > Délais par
    # type d'OF, formulaire res.company natif).

    # ----------------------------------------------------------------
    # Sprint 14.24 — Lots 2.1 / 2.2 / 2.3 / 2.4
    # Augustin 2026-05-04 : enrichissements dashboard demandes par client.
    # ----------------------------------------------------------------
    @api.model
    def _get_commercial_vendors_data(self, limit=10):
        """Lot 2.1 — Liste des vendeurs avec leurs stats dossiers + CA + prime.

        La prime est calculee comme placeholder forge sur le module commission
        natif Odoo (5% du CA mois). A remplacer par un vrai calcul une fois
        sale_commission configure.
        """
        Dossier = self.env["engine.dossier"]
        Sale = self.env["sale.order"]
        today = fields.Date.today()
        first_day_month = today.replace(day=1)

        groups = Dossier._read_group(
            domain=[("user_id", "!=", False), ("active", "=", True)],
            groupby=["user_id"],
            aggregates=["__count"],
        )
        vendors = []
        for user, count in groups:
            if not user:
                continue
            sales_month = Sale.search([
                ("user_id", "=", user.id),
                ("state", "=", "sale"),
                ("date_order", ">=", str(first_day_month)),
            ])
            ca_mois = sum(s.amount_untaxed for s in sales_month)
            livres_mois = Dossier.search_count([
                ("user_id", "=", user.id),
                ("state", "=", "livre"),
                ("write_date", ">=", str(first_day_month)),
            ])
            en_cours = Dossier.search_count([
                ("user_id", "=", user.id),
                ("state", "not in", ("livre", "archive", "refuse")),
                ("active", "=", True),
            ])
            vendors.append({
                "user_id": user.id,
                "user_name": user.name or "",
                "dossiers_total": count,
                "dossiers_en_cours": en_cours,
                "dossiers_livres_mois": livres_mois,
                "ca_mois": int(ca_mois),
                "prime_estim": int(ca_mois * 0.05),
            })
        vendors.sort(key=lambda v: v["ca_mois"], reverse=True)
        return vendors[:limit]

    @api.model
    def _get_orderpoints_data(self, limit=100):
        """Lot 2.2 — Regles de reapprovisionnement natives stock.warehouse.orderpoint.

        Pour le suivi des "pieces diverses" (consommables, visserie, etc.) avec
        seuils min/max admin metier. Tri : produits sous min en premier.
        """
        Orderpoint = self.env["stock.warehouse.orderpoint"]
        if "stock.warehouse.orderpoint" not in self.env:
            return []
        points = Orderpoint.search([("active", "=", True)], limit=limit)
        result = []
        for op in points:
            product = op.product_id
            if not product:
                continue
            qty_on_hand = product.with_context(
                location=op.location_id.id
            ).qty_available if op.location_id else product.qty_available
            below_min = qty_on_hand < (op.product_min_qty or 0)
            result.append({
                "id": op.id,
                "product_name": product.display_name or "",
                "default_code": product.default_code or "",
                "location_name": op.location_id.display_name if op.location_id else "",
                "min_qty": op.product_min_qty or 0,
                "max_qty": op.product_max_qty or 0,
                "qty_on_hand": qty_on_hand,
                "below_min": below_min,
                "uom_name": op.product_uom.name if op.product_uom else "",
            })
        result.sort(key=lambda r: (not r["below_min"], -(r["min_qty"] or 0)))
        return result

    @api.model
    def _get_dirprod_es_matching_alerts(self, limit=10):
        """Lot 2.3 — Alertes urgence/retard ES + Matching pour Direction prod.

        Centralise dans Dir Prod ce qui apparait deja dans Magasin/Commerce
        afin que la direction n'ait pas a switcher d'onglet pour reagir.
        """
        Dossier = self.env["engine.dossier"]
        now = fields.Datetime.now()
        alerts = []
        for type_OF, label in [("ES", "ES"), ("MATCHING", "Matching")]:
            late = Dossier.search([
                ("type_OF", "=", type_OF),
                ("delai_deadline", "<", now),
                ("state", "not in", ("livre", "archive", "refuse")),
                ("active", "=", True),
            ], order="delai_deadline asc", limit=limit)
            for d in late:
                alerts.append({
                    "id": d.id,
                    "name": d.name or "",
                    "type_OF": type_OF,
                    "label": "%s en retard" % label,
                    "signal": "danger",
                    "partner_name": d.partner_id.display_name if d.partner_id else "",
                    "state": d.state or "",
                    "delai_deadline": fields.Datetime.to_string(d.delai_deadline) if d.delai_deadline else "",
                })
        return alerts

    @api.model
    def _get_direction_ventes_data(self, period="month"):
        """KPIs ventes pour l'onglet Commerce > Ventes, PILOTÉS PAR PÉRIODE
        (v19.0.38.121.0, Augustin) : CA + nb commandes + top vendeurs +
        ventilation pays sur la période choisie (mois / trimestre / année /
        tout). Aligne le comportement sur l'onglet Rentabilité.
        """
        Sale = self.env["sale.order"]
        today = fields.Date.today()
        labels = {
            "month": "ce mois", "quarter": "ce trimestre",
            "year": "cette année", "all": "depuis toujours",
        }
        period = period if period in labels else "month"
        domain = [("state", "=", "sale")]
        if period == "month":
            domain.append(("date_order", ">=", str(today.replace(day=1))))
        elif period == "quarter":
            qm = ((today.month - 1) // 3) * 3 + 1
            domain.append(("date_order", ">=", str(today.replace(month=qm, day=1))))
        elif period == "year":
            domain.append(("date_order", ">=", str(today.replace(month=1, day=1))))
        # 'all' : pas de borne de date.

        sales = Sale.search(domain)
        ca_period = sum(s.amount_untaxed for s in sales)

        by_vendor = {}
        for so in sales:
            if not so.user_id:
                continue
            entry = by_vendor.setdefault(so.user_id.id, {
                "user_id": so.user_id.id,
                "user_name": so.user_id.name,
                "ca": 0.0,
                "count": 0,
            })
            entry["ca"] += so.amount_untaxed
            entry["count"] += 1
        by_vendor_list = list(by_vendor.values())
        for v in by_vendor_list:
            v["ca"] = int(v["ca"])
        by_vendor_list.sort(key=lambda v: v["ca"], reverse=True)

        std_buckets = {"FR": "France", "DE": "Allemagne", "ES": "Espagne", "IT": "Italie"}
        by_country = {b: 0.0 for b in list(std_buckets.values()) + ["Autres pays"]}
        for so in sales:
            country = so.partner_id.country_id if so.partner_id else False
            bucket = std_buckets.get(country.code if country else "", "Autres pays")
            by_country[bucket] += so.amount_untaxed
        by_country_list = [{"label": k, "ca": int(v)} for k, v in by_country.items()]
        by_country_list.sort(key=lambda c: c["ca"], reverse=True)

        return {
            "period": period,
            "period_label": labels[period],
            "ca": int(ca_period),
            "count": len(sales),
            "by_vendor": by_vendor_list[:10],
            "by_country": by_country_list,
        }

    @api.model
    def get_sales_geo_payload(self, period=None):
        """v19.0.38.118.0 — Données pour la carte choroplèthe Europe (BI).

        Agrège les commandes confirmées par PAYS du client (code ISO2 =
        res.country.code, aligné sur les `iso2` du GeoJSON Europe embarqué).
        Retourne par pays : nb de ventes + CA HT. Le frontend (Leaflet,
        réutilisé du natif web_map, sans couche de tuiles) colore chaque
        pays selon l'intensité.

        period : 'month' / 'quarter' / 'year' / 'all' (défaut 'all').
        """
        Sale = self.env["sale.order"]
        domain = [("state", "in", ("sale", "done"))]
        today = fields.Date.today()
        if period == "month":
            domain.append(("date_order", ">=", str(today.replace(day=1))))
        elif period == "quarter":
            qm = ((today.month - 1) // 3) * 3 + 1
            domain.append(("date_order", ">=", str(today.replace(month=qm, day=1))))
        elif period == "year":
            domain.append(("date_order", ">=", str(today.replace(month=1, day=1))))
        sales = Sale.search(domain)
        geo = {}
        for so in sales:
            country = so.partner_id.country_id if so.partner_id else False
            if not country or not country.code:
                continue
            e = geo.setdefault(country.code.upper(), {
                "iso2": country.code.upper(),
                "name": country.name,
                "count": 0,
                "ca": 0.0,
            })
            e["count"] += 1
            e["ca"] += so.amount_untaxed or 0.0
        countries = list(geo.values())
        for c in countries:
            c["ca"] = round(c["ca"])
        countries.sort(key=lambda c: c["count"], reverse=True)
        max_count = max((c["count"] for c in countries), default=0)
        total_ca = sum(c["ca"] for c in countries)
        total_count = sum(c["count"] for c in countries)
        return {
            "countries": countries,
            "max_count": max_count,
            "total_ca": total_ca,
            "total_count": total_count,
            "period": period or "all",
        }

    # ----------------------------------------------------------------
    # v19.0.30.0.19 — Sprint Costing E2E Phase 4 : Rentabilité
    # ----------------------------------------------------------------
    @api.model
    def _get_rentabilite_payload(self, filters):
        """Payload pour le sub-dashboard Rentabilité (Dir prod / Dir Gen).

        Retourne :
          - KPIs globaux : moteurs livrés mois, CA mois, coût mois, marge
            mois, marge moyenne par moteur.
          - Liste des moteurs livrés ce mois (ou période filtrée) avec
            breakdown coût matières / MO / total + CA + marge.
          - Top 3 marges les plus hautes et Top 3 les plus basses sur la
            période.

        Source data : engine.dossier (clef pivot lot_producing_id =
        lot_id du dossier). On agrège production_material_cost +
        production_labor_cost + production_invoiced_amount qui sont
        computed sur engine.dossier (Sprint Costing Phase 4).

        Filtres acceptés (filters dict) :
          - period : "month" (défaut) / "quarter" / "year" / "all"
          - type_OF : code (MATCHING/ES/USINAGE/GARANTIE/ASSEMBLAGE)
          - motor_serie_id : id product.template
          - partner_id : id res.partner
        """
        from datetime import timedelta

        filters = filters or {}
        period = filters.get("period") or "month"
        type_of = filters.get("type_OF") or None
        motor_serie_id = filters.get("motor_serie_id") or None
        partner_id = filters.get("partner_id") or None

        Dossier = self.env["engine.dossier"]

        today = fields.Date.today()
        if period == "year":
            date_from = today.replace(month=1, day=1)
        elif period == "quarter":
            # Premier jour du trimestre courant
            quarter_start_month = ((today.month - 1) // 3) * 3 + 1
            date_from = today.replace(month=quarter_start_month, day=1)
        elif period == "all":
            date_from = None
        else:  # month
            date_from = today.replace(day=1)

        # v19.0.38.117.0 (Augustin 2026-06-07) — périmètre ÉLARGI aux dossiers
        # EN COURS (pas seulement les livrés) : le dashboard n'est jamais vide
        # et montre le coût engagé à ce jour des moteurs en atelier. On garde :
        #   - les dossiers LIVRÉS dans la période (date_delivery dans la fenêtre)
        #   - + TOUS les dossiers en cours (pas encore livrés, actifs, non refusés)
        # Les en-cours portent un coût PARTIEL (matières + MO consommées jusqu'ici)
        # → marge potentiellement gonflée vs CA déjà facturé ; l'état est affiché.
        base_domain = [
            ("type_OF", "!=", False),
            ("active", "=", True),
            ("state", "not in", ["refuse"]),
        ]
        if date_from is not None:
            date_from_str = fields.Datetime.to_string(
                fields.Datetime.to_datetime(date_from))
            # livré dans la période OU en cours (date_delivery non posée)
            base_domain += ["|",
                            ("date_delivery", ">=", date_from_str),
                            ("date_delivery", "=", False)]
        # else (period=all) : tout l'actif non refusé avec un type_OF.

        domain = list(base_domain)
        if type_of:
            domain.append(("type_OF", "=", type_of))
        if motor_serie_id:
            domain.append(("motor_serie_id", "=", motor_serie_id))
        if partner_id:
            domain.append(("partner_id", "=", partner_id))

        dossiers = Dossier.search(domain, order="date_delivery desc, id desc", limit=200)

        # Helper : sérialise un dossier en row analytique.
        def dossier_data(d):
            material = float(d.production_material_cost or 0.0)
            labor = float(d.production_labor_cost or 0.0)
            total = float(d.production_real_cost or 0.0)
            invoiced = float(d.production_invoiced_amount or 0.0)
            margin = float(d.production_margin or 0.0)
            margin_pct = float(d.production_margin_pct or 0.0)
            return {
                "id": d.id,
                "ref": d.ref or "",
                "name": d.name or d.ref or "",
                "type_OF": d.type_OF or "",
                "state": d.state or "",
                "state_label": dict(d._fields["state"].selection).get(d.state, d.state or "") if d.state else "",
                "partner_id": d.partner_id.id if d.partner_id else 0,
                "partner_name": d.partner_id.display_name if d.partner_id else "",
                "motor_serie_id": d.motor_serie_id.id if d.motor_serie_id else 0,
                "motor_serie_name": d.motor_serie_id.name if d.motor_serie_id else "",
                "lot_id": d.lot_id.id if d.lot_id else 0,
                "lot_name": d.lot_id.name if d.lot_id else "",
                "date_delivery": fields.Datetime.to_string(d.date_delivery) if d.date_delivery else "",
                "material_cost": material,
                "labor_cost": labor,
                "total_cost": total,
                "invoiced_amount": invoiced,
                "margin": margin,
                "margin_pct": margin_pct,
                "currency": d.currency_id.symbol if d.currency_id else "€",
            }

        rows = [dossier_data(d) for d in dossiers]

        # KPIs globaux sur la période
        total_count = len(rows)
        total_material = sum(r["material_cost"] for r in rows)
        total_labor = sum(r["labor_cost"] for r in rows)
        total_cost = sum(r["total_cost"] for r in rows)
        total_invoiced = sum(r["invoiced_amount"] for r in rows)
        total_margin = total_invoiced - total_cost
        avg_margin = (total_margin / total_count) if total_count else 0.0
        avg_margin_pct = (total_margin / total_invoiced * 100.0) if total_invoiced else 0.0

        kpis = {
            "count": total_count,
            "material_cost": total_material,
            "labor_cost": total_labor,
            "total_cost": total_cost,
            "invoiced_amount": total_invoiced,
            "margin": total_margin,
            "avg_margin": avg_margin,
            "avg_margin_pct": avg_margin_pct,
        }

        # v19.0.38.117.0 — Coût MOYEN par type de flux (Matching / ES / Usinage
        # / Garantie). Comparaison transversale : INDÉPENDANTE du chip "Type
        # d'OF" (qui ne filtre que la table détail), agrégée sur le périmètre
        # de la période (livrés + en cours). Un flux à 0 reste affiché (ligne
        # vide) pour que la structure soit lisible même sans donnée.
        flow_dossiers = Dossier.search(base_domain, limit=2000)
        by_flow_map = {}
        for d in flow_dossiers:
            entry = by_flow_map.setdefault(d.type_OF, {
                "count": 0, "delivered": 0,
                "material": 0.0, "labor": 0.0, "total": 0.0,
                "invoiced": 0.0,
            })
            entry["count"] += 1
            if d.state in ("livre", "archive"):
                entry["delivered"] += 1
            entry["material"] += float(d.production_material_cost or 0.0)
            entry["labor"] += float(d.production_labor_cost or 0.0)
            entry["total"] += float(d.production_real_cost or 0.0)
            entry["invoiced"] += float(d.production_invoiced_amount or 0.0)

        by_flow = []
        for code, label in Dossier._fields["type_OF"].selection:
            e = by_flow_map.get(code, {
                "count": 0, "delivered": 0,
                "material": 0.0, "labor": 0.0, "total": 0.0, "invoiced": 0.0,
            })
            n = e["count"]
            margin = e["invoiced"] - e["total"]
            by_flow.append({
                "code": code,
                "label": label,
                "count": n,
                "delivered": e["delivered"],
                "avg_material": (e["material"] / n) if n else 0.0,
                "avg_labor": (e["labor"] / n) if n else 0.0,
                "avg_total": (e["total"] / n) if n else 0.0,
                "avg_invoiced": (e["invoiced"] / n) if n else 0.0,
                "avg_margin": (margin / n) if n else 0.0,
                "margin_pct": (margin / e["invoiced"] * 100.0) if e["invoiced"] else 0.0,
            })

        # v19.0.38.118.0 (Augustin 2026-06-07) — Top 5 par SÉRIE MOTEUR (et
        # non plus par dossier). On agrège les moteurs de la période par
        # série (motor_serie_id) et on classe par marge € cumulée. Réponse
        # directe à « top 5 du type moteur le plus rentable, pas par dossier ».
        series_map = {}
        for r in rows:
            sid = r["motor_serie_id"]
            if not sid:
                continue
            e = series_map.setdefault(sid, {
                "id": sid,
                "name": r["motor_serie_name"] or "—",
                "count": 0, "total": 0.0, "invoiced": 0.0,
            })
            e["count"] += 1
            e["total"] += r["total_cost"]
            e["invoiced"] += r["invoiced_amount"]
        top_series = []
        for e in series_map.values():
            margin = e["invoiced"] - e["total"]
            top_series.append({
                "id": e["id"],
                "name": e["name"],
                "count": e["count"],
                "total_cost": e["total"],
                "invoiced": e["invoiced"],
                "avg_cost": (e["total"] / e["count"]) if e["count"] else 0.0,
                "margin": margin,
                "avg_margin": (margin / e["count"]) if e["count"] else 0.0,
                "margin_pct": (margin / e["invoiced"] * 100.0) if e["invoiced"] else 0.0,
            })
        top_series.sort(key=lambda s: s["margin"], reverse=True)
        top_series = top_series[:5]

        # Filtres dispos pour le SmartFilterBar
        type_of_options = [
            {"id": code, "label": label}
            for code, label in Dossier._fields["type_OF"].selection
        ]
        period_options = [
            {"id": "month",   "label": "Ce mois"},
            {"id": "quarter", "label": "Ce trimestre"},
            {"id": "year",    "label": "Cette année"},
            {"id": "all",     "label": "Tout"},
        ]

        return {
            "period": period,
            "type_OF": type_of or "",
            "kpis": kpis,
            "by_flow": by_flow,
            "top_series": top_series,
            "rows": rows,
            "filters": {
                "period_options": period_options,
                "type_of_options": type_of_options,
            },
        }

