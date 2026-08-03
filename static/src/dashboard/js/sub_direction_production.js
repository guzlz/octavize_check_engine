/** @odoo-module **/
// Sous-dashboard Direction production.

import { useService } from "@web/core/utils/hooks";
import { Component, onWillStart, useState } from "@odoo/owl";
import { View } from "@web/views/view";

import { StatCard } from "./stat_card";
import { SmartFilterBar } from "./smart_filter_bar";
import { SectionHeader } from "./section_header";
import { EmptyState } from "./empty_state";
import { UnreadDot } from "./unread_dot";
import { useDashboardRefresh } from "./use_dashboard_refresh";

const TAB_KEY = "octavize_check_engine.direction_production.activeTab";
// v3.11.16 (2026-05-09) : ajout onglet "À planifier" pour le directeur de
// production (retour client : c'est lui qui saisit les 8 dates planifiées
// du dossier après validation de la facture d'acompte).
// v3.11.75 (2026-05-09) : sub-vue Dir prod simplifiée à 2 tabs :
//   1. À planifier — dossiers à planifier + dossiers à revoir (post réception)
//   2. Planning — Gantt natif global de toute la charge atelier
// Les anciens tabs Valorisation/Magasin/Rectification/Fabrication sont
// dropped (redondants avec les sub-vues sidebar dédiées).
// v19.0.38.61.0 (Augustin 2026-06-05) — onglet « Réassort moteurs » : le
// planificateur des règles de réassort MOTEURS (Fabriquer en stock) appartient
// au directeur de production, pas au magasin (qui ne gère que le réassort des
// pièces).
const VALID_TABS = ["a_planifier", "planning", "reassort_moteurs", "of_bloques"];
const DEFAULT_TAB = "a_planifier";

class DashboardDirectionProduction extends Component {
    static template = "octavize_check_engine.DashboardDirectionProduction";
    static components = { StatCard, SmartFilterBar, SectionHeader, EmptyState, UnreadDot, View };
    static props = { "*": true };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");

        this.state = useState({
            loading: true,
            error: null,
            data: null,
            activeTab: this._loadTab(),
        });
        this._fetchSeq = 0;

        onWillStart(async () => { await this._fetch();

 });

        // Augustin 2026-05-03 (S2bis) : ecoute le refresh global
        useDashboardRefresh(() => this._fetch());
    }

    _loadTab() {
        try {
            const raw = window.localStorage.getItem(TAB_KEY);
            if (raw && VALID_TABS.includes(raw)) return raw;
        } catch (e) { /* ignore */ }
        return DEFAULT_TAB;
    }

    _persistTab(tabId) {
        try { window.localStorage.setItem(TAB_KEY, tabId); } catch (e) { /* ignore */ }
    }

    async _fetch() {
        const seq = ++this._fetchSeq;
        this.state.loading = true;
        this.state.error = null;
        try {
            const data = await this.orm.call(
                "engine.dashboard",
                "get_sub_dashboard_payload",
                ["direction_production", { tab: this.state.activeTab }],
            );
            if (seq !== this._fetchSeq) return;
            this.state.data = data || {};
        } catch (e) {
            if (seq !== this._fetchSeq) return;
            this.state.error = "Donnees indisponibles";
            this.state.data = null;
        } finally {
            if (seq === this._fetchSeq) {
                this.state.loading = false;
            }
        }
    }

    // Augustin 2026-05-31 : une pastille de carte ne disparaît QUE lorsqu'on
    // clique dessus (ouverture de l'enregistrement). Plus d'auto-mark au timer.
    async _markRead(model, id) {
        if (!model || !id) return;
        try {
            await this.orm.call(
                "engine.dashboard", "mark_elements_read",
                [[{ model, id }]],
            );
        } catch (e) { /* ignore */ }
        // Reflète localement sur les listes de l'onglet actif.
        const data = this.state.data || {};
        const lists = [
            data.dossiers_to_plan, data.es_matching_alerts,
        ];
        for (const list of lists) {
            for (const it of (list || [])) {
                if (it && it.id === id) it.unread = false;
            }
        }
    }

    onTabChange(tabId) {
        if (!VALID_TABS.includes(tabId)) return;
        if (tabId === this.state.activeTab) return;
        this.state.activeTab = tabId;
        this._persistTab(tabId);
        // v19.0.38.252.0 — marque le sous-onglet lu (jamais fait avant :
        // pastille « À planifier » collée). Même pattern que sub_demontage.
        if (this.props.onMarkRead) {
            this.props.onMarkRead(`direction_production.${tabId}`);
        }
        this._fetch();
    }

    _notificationForTab(tabId) {
        return (this.props.notifications && this.props.notifications[tabId]) || {};
    }

    get tabChips() {
        return [
            { id: "a_planifier", label: "À planifier",  icon: "fa-clipboard" },
            { id: "planning",   label: "Planning",     icon: "fa-calendar" },
            { id: "reassort_moteurs", label: "Réassort", icon: "fa-industry" },
            // v19.0.38.205.0 (Inc M) — tour de contrôle : OF bloqués tous flux.
            { id: "of_bloques", label: "Dossiers bloqués", icon: "fa-exclamation-triangle" },
        ].map((chip) => {
            const notif = this._notificationForTab(chip.id);
            return { ...chip, unread: notif.unread, unreadCount: notif.item_count || notif.count };
        });
    }

    // v19.0.38.61.0 — planificateur des règles de réassort, encastré (même
    // mécanisme que le Gantt). Boutons « Commander » / « Fabriquer » de la vue
    // inherit view_orderpoint_list_refurbish_button.
    // v19.0.38.62.0 (Augustin 2026-06-05) — AUCUN filtre par défaut : la vue
    // montre TOUTES les règles. Le directeur de production restreint via les
    // filtres « Moteurs » / « Pièces » et ses favoris.
    get orderpointMotorsViewProps() {
        if (!this._orderpointMotorsViewProps) {
            this._orderpointMotorsViewProps = {
                type: "list",
                resModel: "stock.warehouse.orderpoint",
                searchViewId: false,
                display: { controlPanel: { layoutActions: false } },
            };
        }
        return this._orderpointMotorsViewProps;
    }

    // v3.11.75 : props memoizées pour le Gantt natif (cf sub_demontage).
    get ganttViewProps() {
        if (!this._ganttViewProps) {
            this._ganttViewProps = {
                type: "gantt",
                resModel: "planning.slot",
                display: { controlPanel: { layoutActions: false } },
            };
        }
        return this._ganttViewProps;
    }

    get dossiersToPlan() { return (this.state.data && this.state.data.dossiers_to_plan) || []; }

    async openDossierPlanification(dossierId) {
        // v3.25-y : pointe vers l'action client custom DossierPlanification
        // (tag octavize_check_engine.dossier_planification) qui inclut le
        // bouton "Valider la planification". Sans ça, le dir prod ne peut
        // pas marquer la planif comme validée → la carte ne disparaît
        // jamais du dashboard et l'activité reste ouverte.
        await this._markRead("engine.dossier", dossierId);
        // v19.0.38.146.0 — l'action xmlid "action_engine_dossier_planification"
        // n'existe pas (jamais déclarée). On appelle la méthode serveur
        // engine.dossier.action_open_planification qui retourne directement
        // l'action client (tag dossier_planification) correctement formatée.
        const action = await this.orm.call(
            "engine.dossier", "action_open_planification", [dossierId],
        );
        await this.action.doAction(action);
    }

    async openDossierForm(dossierId) {
        await this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "engine.dossier",
            res_id: dossierId,
            view_mode: "form",
            views: [[false, "form"]],
            target: "current",
        });
    }

    get kpis() { return (this.state.data && this.state.data.kpis) || {}; }
    get chainSteps() { return (this.state.data && this.state.data.chain_steps) || []; }
    get moToPlan() { return (this.state.data && this.state.data.mo_to_plan) || []; }
    get woToPlan() { return (this.state.data && this.state.data.wo_to_plan) || []; }
    get demontageWorkorders() { return (this.state.data && this.state.data.demontage_workorders) || []; }
    get demontagePlanning() { return (this.state.data && this.state.data.demontage_planning) || []; }
    get magasin() { return (this.state.data && this.state.data.magasin) || {}; }
    get usinage() { return (this.state.data && this.state.data.usinage) || {}; }
    get assemblage() { return (this.state.data && this.state.data.assemblage) || {}; }
    // Sprint 14.24 Lot 2.3 — alertes ES + Matching centralisees Dir Prod
    get esMatchingAlerts() { return (this.state.data && this.state.data.es_matching_alerts) || []; }
    // v19.0.38.205.0 (Inc M) — vue chef transversale : OF bloqués tous flux.
    get ofBloques() { return (this.state.data && this.state.data.of_bloques) || []; }

    // v19.0.38.220.0 / v19.0.38.221.0 (Augustin) — DOSSIERS MOTEUR bloqués
    // (anti-bruit) : 1 carte par dossier, et DANS chaque dossier on regroupe les
    // opérations par RAISON (même blocage + même acteur) → une raison répétée sur
    // 5 ops s'affiche 1 fois avec la liste des ops dessous. Conserve l'ordre.
    get ofBloquesGroupes() {
        const groups = [];
        const byKey = {};
        for (const wo of this.ofBloques) {
            const key = wo.dossier_id || wo.dossier_ref || wo.production_name;
            if (byKey[key] === undefined) {
                byKey[key] = groups.length;
                groups.push({
                    key,
                    dossier_ref: wo.dossier_ref || wo.production_name,
                    type_OF: wo.type_OF,
                    // v19.0.38.221.0 — couleur du flux = SOURCE UNIQUE (charte client,
                    // chariot_color du payload), jamais codée en dur.
                    flux_color: wo.chariot_color || "#6b7280",
                    partner_name: wo.partner_name,
                    op_count: 0,
                    reasons: [],
                    _rkey: {},
                });
            }
            const g = groups[byKey[key]];
            g.op_count += 1;
            const rk = (wo.block_short || "") + "|" + (wo.block_actor || "");
            if (g._rkey[rk] === undefined) {
                g._rkey[rk] = g.reasons.length;
                g.reasons.push({
                    block_short: wo.block_short,
                    block_actor: wo.block_actor,
                    block_reason_full: wo.block_reason_full,
                    ops: [],
                });
            }
            g.reasons[g._rkey[rk]].ops.push(wo);
        }
        return groups;
    }

    async openRecord(model, id) {
        if (!id) return;
        await this._markRead(model, id);
        await this.action.doAction({
            type: "ir.actions.act_window",
            res_model: model,
            res_id: id,
            views: [[false, "form"]],
            target: "current",
        });
    }

    async openMo(mo) { await this.openRecord("engine.refurbish.order", mo.id); }
    // Augustin 2026-05-03 : la vue Direction production sert au manager
    // a planifier — cliquer sur un WO doit ouvrir l'OF parent (vue
    // d'ensemble + actions decisives) plutot que le WO seul (peu de
    // valeur ajoutee a ce niveau de pilotage).
    async openWorkorder(wo) {
        const productionId = wo.refurbish_order_id || wo.production_id_id;
        if (productionId) {
            await this.openRecord("engine.refurbish.order", productionId);
        } else {
            // Fallback : si l'OF parent n'est pas dans le payload, ouvre quand
            // meme le WO pour eviter de bloquer le navigateur.
            await this.openRecord("engine.refurbish.operation", wo.id);
        }
    }
    async openMotor(model) { await this.openRecord("product.template", model.id); }
    async openLot(lot) { await this.openRecord("stock.lot", lot.id); }
    // v19.0.38.158.0 (Lot 2 drop chariots) — openChariot supprimé (la liste
    // magasin.chariots du payload Direction prod est retirée, plus de chariots).
    async openDossier(dossier) { await this.openRecord("engine.dossier", dossier.id); }
    async openPlanningGantt() {
        // v3.11.52 : action custom avec groupBy workcenter > resource (ordre workflow).
        await this.action.doAction("octavize_check_engine.action_planning_atelier_gantt");
    }
}

export { DashboardDirectionProduction };
