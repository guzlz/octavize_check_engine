/** @odoo-module **/
// Sous-dashboard Assemblage — OF a assembler + OF en cours d'assemblage.
//
// Sources :
//   - dossiers en state 'prep_assemblage' / 'assemblage' / 'cq_final'
//   - workcenter MONT (Assemblage) + workcenter QUAL (CQ final)
//   - chariots matching is_complete=True (planifies par le magasin)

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
// v3.11.24 (2026-05-09) : embed Gantt natif Odoo dans la sub-vue Fabrication.
import { View } from "@web/views/view";

const FILTER_KEY = "octavize_check_engine.assemblage.filter";
const AUTO_MARK_DELAY_MS = 1500;
// v3.11.13 (2026-05-09) : refonte chips Fabrication alignée brief client.
const VALID_FILTERS = ["planifie", "en_cours", "a_livrer"];
const DEFAULT_FILTER = "planifie";

class DashboardAssemblage extends Component {
    static template = "octavize_check_engine.DashboardAssemblage";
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
            filter: this._loadFilter(),
            selectedOf: null,
            dateRange: { preset: "all", date_from: "", date_to: "" },
            planningView: window.localStorage.getItem("grev.planning_view.assemblage") || "day",
            planningOffset: 0,
        });
        this._fetchSeq = 0;

        // v3.11.58 : memoize ganttViewProps (cf sub_demontage.js commentaire).
        // v3.11.62 : Gantt identique partout (cf sub_demontage commentaire).
        // v3.12.3 (2026-05-10) : filtre workcenters Fabrication+CQ Final
        // (ids 27, 7). v3.12.7 : bascule sur engine_workcenter_id (cohérent
        // avec sub_usinage, englobe slots WO + RO).
        // v19.0.30.0.13 : exclure les planning.slot orphelins (sans
        // engine_dossier_id) pour éviter le lipsum demo Odoo natif dans le
        // Gantt embarqué Fabrication.
        this._ganttViewProps = {
            type: "gantt",
            resModel: "planning.slot",
            domain: [
                ["engine_workcenter_id.code", "=", "ASSY"],
                ["engine_dossier_id", "!=", false],
            ],
            display: { controlPanel: { layoutActions: false } },
        };

        onWillStart(async () => { await this._fetch(); });

        // Augustin 2026-05-03 (S2bis) : ecoute le refresh global
        useDashboardRefresh(() => this._fetch());
    }

    _loadFilter() {
        try {
            const raw = window.localStorage.getItem(FILTER_KEY);
            if (raw && VALID_FILTERS.includes(raw)) return raw;
        } catch (e) {/* ignore */}
        return DEFAULT_FILTER;
    }

    _persistFilter(f) {
        try { window.localStorage.setItem(FILTER_KEY, f); } catch (e) {/* ignore */}
    }

    async _fetch() {
        const seq = ++this._fetchSeq;
        this.state.loading = true;
        this.state.error = null;
        try {
            const data = await this.orm.call(
                "engine.dashboard",
                "get_sub_dashboard_payload",
                ["assemblage", {
                    // v19.0.38.143.0 — vue simplifiée : dossiers en fabrication.
                    filter: "all",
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
        for (const d of (data.dossiers || [])) {
            if (d && d.unread && d.id) elements.push({ model: "engine.dossier", id: d.id });
        }
        for (const day of (data.planning_days || [])) {
            for (const d of (day.dossiers || [])) {
                if (d && d.unread && d.id) elements.push({ model: "engine.dossier", id: d.id });
            }
        }
        // Dedup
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
            for (const d of (data.dossiers || [])) { if (d) d.unread = false; }
            for (const day of (data.planning_days || [])) {
                for (const d of (day.dossiers || [])) { if (d) d.unread = false; }
            }
        } catch (e) { /* ignore */ }
    }

    onFilterChange(filterId) {
        if (!VALID_FILTERS.includes(filterId)) return;
        this.state.filter = filterId;
        this._persistFilter(filterId);
        // v19.0.38.252.0 — marque le sous-onglet lu (jamais fait avant :
        // pastille collée). Même pattern que sub_demontage.
        if (this.props.onMarkRead) {
            this.props.onMarkRead(`assemblage.${filterId}`);
        }
        this._fetch();
    }

    // Augustin 2026-05-03 (S5) : callbacks OfFilterAutocomplete
    onOfSelect(of) { this.state.selectedOf = of; this._fetch(); }
    onOfClear() { this.state.selectedOf = null; this._fetch(); }

    // Augustin 2026-05-03 (S7) : callback dateRange SmartFilterBar
    onDateRangeChange(dr) { this.state.dateRange = dr || { preset: "all", date_from: "", date_to: "" }; this._fetch(); }

    _notificationForFilter(filterId) {
        return (this.props.notifications && this.props.notifications[filterId]) || {};
    }

    get filterChips() {
        return [
            { id: "planifie", label: "Planifié",  icon: "fa-clock-o" },
            { id: "en_cours", label: "En cours",  icon: "fa-cogs" },
            { id: "a_livrer", label: "À livrer",  icon: "fa-truck" },
        ].map((chip) => {
            const notif = this._notificationForFilter(chip.id);
            return { ...chip, unread: notif.unread, unreadCount: notif.item_count || notif.count };
        });
    }

    get kpis() { return (this.state.data && this.state.data.kpis) || {}; }
    // v19.0.39.x (Augustin 2026-06-10) — COLONNE FAB UNIQUE : `dossiers` contient
    // désormais les OF clients ET les OF fabrication magasin (réassort), chacun
    // avec son étiquette de flux (flow_badge). Plus de liste `fab_magasin` à part.
    get dossiers() { return (this.state.data && this.state.data.dossiers) || []; }

    // v3.11.58 : props memoizées dans setup() (cf sub_demontage.js).
    get ganttViewProps() { return this._ganttViewProps; }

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
        try { window.localStorage.setItem("grev.planning_view.assemblage", view); } catch (e) {}
        this._fetch();
    }
    onPlanningPrev() { if (!this.planningMeta.has_prev) return; this.state.planningOffset -= 1; this._fetch(); }
    onPlanningNext() { if (!this.planningMeta.has_next) return; this.state.planningOffset += 1; this._fetch(); }
    onPlanningReset() { if (this.state.planningOffset === 0) return; this.state.planningOffset = 0; this._fetch(); }

    async startAssemblyWO(wo) {
        try {
            // v19.0.37.38.0 — propager l'action retournée par button_start
            // (gate présence pièces / wizard) sinon le clic ne fait rien.
            const result = await this.orm.call("engine.refurbish.operation", "button_start", [wo.id]);
            // v19.0.38.142.0 (Augustin 2026-06-08) — démarrer la fabrication depuis
            // le dashboard DOIT emmener sur l'OF (sinon la carte disparaît sans
            // feedback). Ouverture de l'OF après démarrage (et wizard éventuel).
            if (result && result.type) {
                await this.action.doAction(result, { onClose: () => this.openWorkorder(wo) });
            } else {
                this.notification.add(`Démarrage assemblage : ${wo.name}`, { type: "success" });
                await this.openWorkorder(wo);
            }
        } catch (e) {
            this.notification.add(`Impossible de démarrer : ${e.message || e}`, { type: "danger" });
        }
    }

    async finishAssemblyWO(wo) {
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

    async openDossier(dossier) {
        // v19.0.34.0.11 (Augustin 2026-05-26) — Clic sur la card Fabrication
        // → on ouvre l'OF (mrp.production) si elle existe, sinon le dossier.
        // L'opérateur fabrication doit accéder à son OF pour démarrer/finir
        // les WO, pas à la vue dossier (qui est du scope commercial/atelier).
        if (dossier.production_id) {
            await this.action.doAction({
                type: "ir.actions.act_window",
                res_model: "engine.refurbish.order",
                res_id: dossier.production_id,
                views: [[false, "form"]],
                target: "current",
            });
            return;
        }
        await this.action.doAction({
            type: "ir.actions.act_window", res_model: "engine.dossier",
            res_id: dossier.id, views: [[false, "form"]], target: "current",
        });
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

    async openPlanningGantt() {
        await this.action.doAction("octavize_check_engine.action_planning_atelier_gantt");
    }
}

export { DashboardAssemblage };
