/** @odoo-module **/
// Sous-dashboard Usinage — operations rectif/usinage par operation et planning.
//
// Couvre : workcenter USIN + workcenter RECT (rectification) + dossiers
// type_OF=USINAGE. L'operateur voit les operations a executer + planning
// par operation (Surfacage, Alesage, Chemisage, etc.) ou planning unifie
// par jour avec toutes les operations.

import { useService } from "@web/core/utils/hooks";
import { Component, onWillStart, useState } from "@odoo/owl";

import { StatCard } from "./stat_card";
import { SmartFilterBar } from "./smart_filter_bar";
import { ActionPill } from "./action_pill";
import { SectionHeader } from "./section_header";
import { EmptyState } from "./empty_state";
import { UnreadDot } from "./unread_dot";
import { useDashboardRefresh } from "./use_dashboard_refresh";
import { OfFilterAutocomplete } from "./of_filter_autocomplete";
// v3.11.25 (2026-05-09) : embed Gantt natif Odoo dans la sub-vue Rectification.
import { View } from "@web/views/view";

const AUTO_MARK_DELAY_MS = 1500;

// v3.11.13 (2026-05-09) : refonte chips Rectification alignée brief client.
// Anciens IDs (par_operation/unifie) gardés en alias pour ne pas casser
// les valeurs en localStorage existantes.
const VIEW_KEY = "octavize_check_engine.usinage.view";
const VALID_VIEWS = ["planifie", "en_cours", "a_livrer", "par_operation", "unifie"];
const DEFAULT_VIEW = "planifie";

class DashboardUsinage extends Component {
    static template = "octavize_check_engine.DashboardUsinage";
    static components = {
        StatCard, SmartFilterBar, ActionPill, SectionHeader, EmptyState,
        UnreadDot, OfFilterAutocomplete, View,
    };
    static props = { "*": true };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");

        this.state = useState({
            loading: true,
            error: null,
            data: null,
            view: this._loadView(),
            selectedOf: null,
            dateRange: { preset: "all", date_from: "", date_to: "" },
            planningView: window.localStorage.getItem("grev.planning_view.usinage") || "day",
            planningOffset: 0,
        });
        this._fetchSeq = 0;

        // v3.11.58 : memoize ganttViewProps (cf sub_demontage.js commentaire).
        // v3.11.62 : Gantt identique partout (cf sub_demontage commentaire).
        // v3.12.3 (2026-05-10) : filtre workcenter Rectification (id 28).
        // v3.12.7 (2026-05-10) : bascule sur engine_workcenter_id pour
        // inclure aussi les slots des repair.order Rectif (workorder_id
        // est False sur ces slots, donc workorder_workcenter_id aussi).
        // v19.0.30.0.13 : exclure les planning.slot orphelins (sans
        // engine_dossier_id) pour éviter l'affichage de slots lipsum / demo
        // Odoo natifs. Le Gantt plein écran (Dir Prod) n'a pas ce souci car
        // il filtre côté action XML.
        this._ganttViewProps = {
            type: "gantt",
            resModel: "planning.slot",
            domain: [
                ["engine_workcenter_id.code", "=", "RECT"],
                ["engine_dossier_id", "!=", false],
            ],
            display: { controlPanel: { layoutActions: false } },
        };

        onWillStart(async () => { await this._fetch(); });

        // Augustin 2026-05-03 (S2bis) : ecoute le refresh global
        useDashboardRefresh(() => this._fetch());
    }

    _loadView() {
        try {
            const raw = window.localStorage.getItem(VIEW_KEY);
            if (raw && VALID_VIEWS.includes(raw)) return raw;
        } catch (e) {/* ignore */}
        return DEFAULT_VIEW;
    }

    _persistView(v) {
        try { window.localStorage.setItem(VIEW_KEY, v); } catch (e) {/* ignore */}
    }

    async _fetch() {
        const seq = ++this._fetchSeq;
        this.state.loading = true;
        this.state.error = null;
        try {
            const data = await this.orm.call(
                "engine.dashboard",
                "get_sub_dashboard_payload",
                ["usinage", {
                    // v19.0.38.143.0 — vue simplifiée : toutes les rectifs actives.
                    view: "all",
                    of_id: this.state.selectedOf ? this.state.selectedOf.id : null,
                    date_range: this.state.dateRange,
                    planning_view: this.state.planningView,
                    planning_offset: this.state.planningOffset,
                }],
            );
            if (seq !== this._fetchSeq) return;
            this.state.data = data;
            // v3.11.63 : auto-mark désactivé (spammait mark_*_read en boucle).
        } catch (e) {
            if (seq !== this._fetchSeq) return;
            this.state.error = "Données indisponibles";
            this.state.data = null;
        } finally {
            if (seq === this._fetchSeq) {
                this.state.loading = false;
            }
        }
    }

    _scheduleAutoMark() {
        if (this._autoMarkTimer) clearTimeout(this._autoMarkTimer);
        this._autoMarkTimer = setTimeout(() => this._autoMarkVisibleElements(),
                                         AUTO_MARK_DELAY_MS);
    }

    async _autoMarkVisibleElements() {
        const data = this.state.data || {};
        const elements = [];
        for (const op of (data.operations || [])) {
            for (const wo of (op.workorders || [])) {
                if (wo && wo.unread && wo.id) elements.push({ model: "engine.refurbish.operation", id: wo.id });
            }
        }
        for (const day of (data.planning_days || [])) {
            for (const wo of (day.workorders || [])) {
                if (wo && wo.unread && wo.id) elements.push({ model: "engine.refurbish.operation", id: wo.id });
            }
        }
        // v19.0.30.0.6 : cartes workcenters portent désormais
        // operations[] (rectif.operation) + workorders[] fallback.
        // L'unread tracking reste sur le WO natif sous-jacent.
        for (const wc of (data.workcenters || [])) {
            for (const op of (wc.operations || [])) {
                const woId = op && op.workorder_id;
                if (op && op.unread && woId) elements.push({ model: "engine.refurbish.operation", id: woId });
            }
            for (const wo of (wc.workorders || [])) {
                if (wo && wo.unread && wo.id) elements.push({ model: "engine.refurbish.operation", id: wo.id });
            }
        }
        for (const p of (data.pieces || [])) {
            if (p && p.unread && p.id) elements.push({ model: "stock.lot", id: p.id });
        }
        const seen = new Set();
        const dedup = elements.filter(e => {
            const k = `${e.model}#${e.id}`;
            if (seen.has(k)) return false;
            seen.add(k);
            return true;
        });
        if (!dedup.length) return;
        try {
            await this.orm.call("engine.dashboard", "mark_elements_read", [dedup]);
            for (const op of (data.operations || [])) {
                for (const wo of (op.workorders || [])) { if (wo) wo.unread = false; }
            }
            for (const day of (data.planning_days || [])) {
                for (const wo of (day.workorders || [])) { if (wo) wo.unread = false; }
            }
            for (const wc of (data.workcenters || [])) {
                for (const op of (wc.operations || [])) { if (op) op.unread = false; }
                for (const wo of (wc.workorders || [])) { if (wo) wo.unread = false; }
            }
            for (const p of (data.pieces || [])) { if (p) p.unread = false; }
        } catch (e) { /* ignore */ }
    }

    onViewChange(viewId) {
        if (!VALID_VIEWS.includes(viewId)) return;
        this.state.view = viewId;
        this._persistView(viewId);
        // v19.0.38.252.0 — marque le sous-onglet lu (jamais fait avant :
        // pastille collée). Même pattern que sub_demontage.
        if (this.props.onMarkRead) {
            this.props.onMarkRead(`usinage.${viewId}`);
        }
        this._fetch();
    }

    _notificationForView(viewId) {
        return (this.props.notifications && this.props.notifications[viewId]) || {};
    }

    // Augustin 2026-05-03 (S5) : callbacks OfFilterAutocomplete
    onOfSelect(of) { this.state.selectedOf = of; this._fetch(); }
    onOfClear() { this.state.selectedOf = null; this._fetch(); }

    // Augustin 2026-05-03 (S7) : callback dateRange SmartFilterBar
    onDateRangeChange(dr) { this.state.dateRange = dr || { preset: "all", date_from: "", date_to: "" }; this._fetch(); }

    get viewChips() {
        return [
            { id: "planifie", label: "Planifié",  icon: "fa-clock-o" },
            { id: "en_cours", label: "En cours",  icon: "fa-cogs" },
            { id: "a_livrer", label: "À livrer",  icon: "fa-truck" },
        ].map((chip) => {
            const notif = this._notificationForView(chip.id);
            return { ...chip, unread: notif.unread, unreadCount: notif.item_count || notif.count };
        });
    }

    get kpis() { return (this.state.data && this.state.data.kpis) || {}; }
    get operations() { return (this.state.data && this.state.data.operations) || []; }
    get planningDays() { return (this.state.data && this.state.data.planning_days) || []; }
    get planningMeta() { return (this.state.data && this.state.data.planning_meta) || { mode: "day", has_prev: false, has_next: false, total: 0 }; }
    get planningSubtitle() {
        const meta = this.planningMeta;
        const labels = { day: "Vue par jour", week: "Vue par semaine" };
        const total = meta.total || 0;
        return `${labels[meta.mode] || ""} — ${total} bucket(s) sur la periode`;
    }
    onPlanningViewChange(view) {
        if (view !== "day" && view !== "week") return;
        if (view === this.state.planningView) return;
        this.state.planningView = view;
        this.state.planningOffset = 0;
        try { window.localStorage.setItem("grev.planning_view.usinage", view); } catch (e) {}
        this._fetch();
    }
    onPlanningPrev() { if (!this.planningMeta.has_prev) return; this.state.planningOffset -= 1; this._fetch(); }
    onPlanningNext() { if (!this.planningMeta.has_next) return; this.state.planningOffset += 1; this._fetch(); }
    onPlanningReset() { if (this.state.planningOffset === 0) return; this.state.planningOffset = 0; this._fetch(); }
    get operationMatrix() { return (this.state.data && this.state.data.operation_matrix) || []; }
    get pieces() { return (this.state.data && this.state.data.pieces) || []; }
    // v19.0.29.0.76 : buckets par workcenter (Bloc / Culasse / Vilo) —
    // structure identique à sub_demontage.workcenters.
    get workcenters() { return (this.state.data && this.state.data.workcenters) || []; }

    // v19.0.30.0.13 : OWL n'évalue pas `state.view in [...]` côté template
    // (le `in` Python-style renvoie undefined). On expose un getter computed
    // pour piloter la visibilité des cartes WC (planifié / en cours / à livrer
    // / par_operation conservé pour rétrocompat localStorage).
    get showWorkcenterCards() {
        const v = this.state.view;
        return v === "planifie" || v === "en_cours" || v === "a_livrer" || v === "par_operation";
    }

    // v3.11.58 : props memoizées dans setup() (cf sub_demontage.js).
    get ganttViewProps() { return this._ganttViewProps; }

    async startWorkorder(wo) {
        try {
            // v19.0.37.38.0 — propager l'action retournée par button_start
            // (pickup chariot / wizard) sinon le clic ne fait rien.
            const result = await this.orm.call("engine.refurbish.operation", "button_start", [wo.id]);
            // v19.0.38.142.0 (Augustin 2026-06-08) — démarrer une rectif depuis
            // le dashboard DOIT emmener sur l'OF (sinon la carte disparaît sans
            // feedback). Ouverture de l'OF après démarrage (et wizard éventuel).
            if (result && result.type) {
                await this.action.doAction(result, { onClose: () => this.openWorkorder(wo) });
            } else {
                this.notification.add(`Démarrage : ${wo.name}`, { type: "success" });
                await this.openWorkorder(wo);
            }
        } catch (e) {
            this.notification.add(`Impossible de démarrer : ${e.message || e}`, { type: "danger" });
        }
    }

    async finishWorkorder(wo) {
        try {
            const result = await this.orm.call("engine.refurbish.operation", "button_finish", [wo.id]);
            if (result && result.type) {
                await this.action.doAction(result, { onClose: () => this._fetch() });
            } else {
                this.notification.add(`Terminé : ${wo.name}`, { type: "success" });
                await this._fetch();
            }
        } catch (e) {
            this.notification.add(`Impossible de terminer : ${e.message || e}`, { type: "danger" });
        }
    }

    async openWorkorder(wo) {
        // v28.0.12 : ouvre la form MO parente (mrp.workorder n'a pas de
        // form view standalone Odoo 19).
        const resId = wo.refurbish_order_id || wo.id;
        const resModel = wo.refurbish_order_id ? "engine.refurbish.order" : "engine.refurbish.operation";
        await this.action.doAction({
            type: "ir.actions.act_window", res_model: resModel,
            res_id: resId, views: [[false, "form"]], target: "current",
        });
    }

    async openRectifWorkorder(wo) {
        // v19.0.33.0.123 (Augustin 2026-05-25) — clic carte Rectif ouvre
        // l'OF parente (mrp.production) au lieu de la form WO standalone,
        // pour aligner sur le comportement Valorisation/Sablage.
        await this.openWorkorder(wo);
    }

    async openParentOf(wo) {
        // v19.0.38.169.x (Lot E — hiérarchie sous-OF) — clic sur le badge
        // « Sous-OF de … » ouvre l'OF carrier (moteur) parent, pour que le
        // rectifieur voie le contexte complet du moteur dont sa pièce dépend.
        // Fallback : si pas de parent, comportement standard (ouvre l'OF de l'op).
        if (wo && wo.parent_of_id) {
            await this.action.doAction({
                type: "ir.actions.act_window",
                res_model: "engine.refurbish.order",
                res_id: wo.parent_of_id,
                views: [[false, "form"]],
                target: "current",
            });
            return;
        }
        await this.openWorkorder(wo);
    }

    async openPlanningGantt() {
        // v3.11.52 : action custom avec groupBy workcenter > resource (ordre workflow).
        await this.action.doAction("octavize_check_engine.action_planning_atelier_gantt");
    }
}

export { DashboardUsinage };
