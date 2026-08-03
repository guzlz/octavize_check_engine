/** @odoo-module **/
// Sous-dashboard Demontage / Metrologie / Sablage / CQ post-demontage.
//
// Couvre les workcenters DEMO, METR, SAND et leurs CQ. Vue unifiee
// "atelier amont" : avant accord client, jusqu'a fin sablage. Les
// operateurs y trouvent leurs WO en queue + ceux en cours, avec actions
// inline Start/Pause/Finish + filtres par poste atelier.
//
// Augustin 2026-05-03 (S4) : suppression du filtre "Mon poste" — vues
// planning globales d'atelier suffisent. Reste : Tous / Demontage /
// Metrologie / Sablage / CQ.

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
// v3.11.25 (2026-05-09) : embed Gantt natif Odoo dans la sub-vue Valorisation.
import { View } from "@web/views/view";

const FILTER_KEY = "octavize_check_engine.demontage.filter";
const AUTO_MARK_DELAY_MS = 1500;
// v3.11.13 (2026-05-09) : refonte chips Valorisation alignée brief client.
// Les anciens chips (all/demo/sand) sont conservés en alias backend
// pour ne pas invalider les valeurs en localStorage existantes.
// v3.24-g (2026-05-15) : drop "metr" + "qual" — workcenters METR/QUAL
// supprimés du module.
const VALID_FILTERS = ["planifie", "diag_en_cours", "sablage_en_cours", "a_livrer",
                       "all", "demo", "sand"];
const DEFAULT_FILTER = "planifie";

class DashboardDemontage extends Component {
    static template = "octavize_check_engine.DashboardDemontage";
    static components = {
        StatCard, SmartFilterBar, ActionPill, SectionHeader, EmptyState,
        UnreadDot, OfFilterAutocomplete, View,
    };
    static props = {
        notifications: { type: Object, optional: true },
        onMarkRead: { type: Function, optional: true },
        "*": true,
    };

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
            // 14.75 : controle planning (jour/semaine + page)
            planningView: window.localStorage.getItem("grev.planning_view.demontage") || "day",
            planningOffset: 0,
        });
        this._fetchSeq = 0;

        // v3.11.58 (2026-05-09) : memoize ganttViewProps — sans cache, le
        // getter retourne un nouvel objet à chaque render → <View> détecte
        // "props changed" → re-mount → re-fetch get_gantt_data + get_views →
        // re-render → loop infini visible dans les logs serveur.
        // v3.11.62 (2026-05-09) : simplification radicale — Gantt identique
        // partout (planif dossier + 3 sub-vues + Planning natif). Drop le
        // filtre par workcenter et le groupBy custom qui causaient les
        // ralentissements / blank screens. L'utilisateur peut filtrer
        // manuellement via la barre de recherche.
        // v3.12.3 (2026-05-10) : filtre workcenters Valorisation+Sablage
        // (ids 1, 2). v3.12.7 : bascule sur engine_workcenter_id (cohérent
        // avec sub_usinage, englobe slots WO + RO).
        // v19.0.30.0.13 : exclure les planning.slot orphelins (sans
        // engine_dossier_id) pour éviter le lipsum demo Odoo natif dans le
        // Gantt embarqué Valorisation.
        // v19.0.38.116.0 (Augustin) — le dashboard Diagnostique couvre l'atelier
        // AMONT = Démontage + Sablage. Avant : domaine `code == "DEM"` (Démontage
        // SEUL) → dès le démontage terminé (slot consommé), le Gantt était VIDE et
        // le Sablage n'apparaissait jamais. On élargit à DEM + SABL et on groupe
        // par poste pour obtenir une colonne « Démontage » et une « Sablage ».
        this._ganttViewProps = {
            type: "gantt",
            resModel: "planning.slot",
            domain: [
                ["engine_workcenter_id.code", "in", ["DEM", "SABL"]],
                ["engine_dossier_id", "!=", false],
            ],
            groupBy: ["engine_workcenter_id"],
            display: { controlPanel: { layoutActions: false } },
        };

        // v3.11.88 (2026-05-09) : drop _markCurrentFilterRead du onWillStart.
        // Le shell appelle déjà _markActiveChildRead au mount + à chaque
        // selectSubDashboard. Doubler ici provoquait un loop : mark →
        // shell.state.notifications change → child re-render → ... → loop.
        onWillStart(async () => {
            await this._fetch();
        });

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
                ["demontage", {
                    // v19.0.38.143.0 — vue simplifiée : toujours « tous les postes,
                    // toutes ops actives » (plus de filtres/chips).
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

    _collectUnreadElements() {
        const out = [];
        const data = this.state.data || {};
        for (const wc of (data.workcenters || [])) {
            for (const wo of (wc.workorders || [])) {
                if (wo.unread) out.push({ model: "engine.refurbish.operation", id: wo.id });
            }
        }
        for (const wo of (data.blocked_24h || [])) {
            if (wo.unread) out.push({ model: "engine.refurbish.operation", id: wo.id });
        }
        for (const day of (data.planning_days || [])) {
            for (const wo of (day.workorders || [])) {
                if (wo.unread) out.push({ model: "engine.refurbish.operation", id: wo.id });
            }
        }
        // Dedup par id (un meme WO peut apparaitre dans buckets + planning)
        const seen = new Set();
        return out.filter(e => {
            const k = `${e.model}#${e.id}`;
            if (seen.has(k)) return false;
            seen.add(k);
            return true;
        });
    }

    _scheduleAutoMark() {
        if (this._autoMarkTimer) clearTimeout(this._autoMarkTimer);
        this._autoMarkTimer = setTimeout(() => this._autoMarkVisibleElements(),
                                         AUTO_MARK_DELAY_MS);
    }

    async _autoMarkVisibleElements() {
        const elements = this._collectUnreadElements();
        if (!elements.length) return;
        try {
            await this.orm.call(
                "engine.dashboard", "mark_elements_read", [elements],
            );
            // Repercute localement : passe les cards en read
            for (const wc of (this.state.data.workcenters || [])) {
                for (const wo of (wc.workorders || [])) wo.unread = false;
            }
            for (const wo of (this.state.data.blocked_24h || [])) wo.unread = false;
            for (const day of (this.state.data.planning_days || [])) {
                for (const wo of (day.workorders || [])) wo.unread = false;
            }
        } catch (e) { /* ignore */ }
    }

    onFilterChange(filterId) {
        if (!VALID_FILTERS.includes(filterId)) return;
        this.state.filter = filterId;
        this._persistFilter(filterId);
        this._fetch();
        this._markCurrentFilterRead();
    }

    // Augustin 2026-05-03 (S5) : callbacks OfFilterAutocomplete
    onOfSelect(of) {
        this.state.selectedOf = of;
        this._fetch();
    }
    onOfClear() {
        this.state.selectedOf = null;
        this._fetch();
    }

    // Augustin 2026-05-03 (S7) : callback dateRange SmartFilterBar
    onDateRangeChange(dr) {
        this.state.dateRange = dr || { preset: "all", date_from: "", date_to: "" };
        this._fetch();
    }

    _notificationForFilter(filterId) {
        return (this.props.notifications && this.props.notifications[filterId]) || {};
    }

    _markCurrentFilterRead() {
        if (this.props.onMarkRead) {
            this.props.onMarkRead(`demontage.${this.state.filter}`);
        }
    }

    get filterChips() {
        return [
            { id: "planifie",         label: "Planifié",         icon: "fa-clock-o" },
            { id: "diag_en_cours",    label: "En cours Diag",    icon: "fa-stethoscope" },
            { id: "sablage_en_cours", label: "En cours Réparation/sablage", icon: "fa-tint" },
            { id: "a_livrer",         label: "À livrer",         icon: "fa-truck" },
        ].map((chip) => {
            const notif = this._notificationForFilter(chip.id);
            return { ...chip, unread: notif.unread, unreadCount: notif.item_count || notif.count };
        });
    }

    get kpis() { return (this.state.data && this.state.data.kpis) || {}; }
    get workcenters() { return (this.state.data && this.state.data.workcenters) || []; }
    get blocked24h() { return (this.state.data && this.state.data.blocked_24h) || []; }

    // v3.11.58 : props memoizées dans setup() pour éviter le re-mount du
    // <View> à chaque render (cause de l'infinite loop RPC).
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
        try { window.localStorage.setItem("grev.planning_view.demontage", view); } catch (e) {}
        this._fetch();
    }
    onPlanningPrev() {
        if (!this.planningMeta.has_prev) return;
        this.state.planningOffset -= 1;
        this._fetch();
    }
    onPlanningNext() {
        if (!this.planningMeta.has_next) return;
        this.state.planningOffset += 1;
        this._fetch();
    }
    onPlanningReset() {
        if (this.state.planningOffset === 0) return;
        this.state.planningOffset = 0;
        this._fetch();
    }

    async startWorkorder(wo) {
        try {
            // v19.0.37.38.0 — button_start du démontage retourne le wizard
            // d'assignation chariot matching ; il FAUT propager l'action sinon
            // le clic ne fait rien (le WO ne démarre pas). cf validatePicking.
            const result = await this.orm.call("engine.refurbish.operation", "button_start", [wo.id]);
            // v19.0.38.142.0 (Augustin 2026-06-08) — démarrer un WO depuis le
            // dashboard DOIT emmener sur l'OF (sinon la carte disparaît, plus de
            // feedback, on reste perdu sur le dashboard). On ouvre l'OF après le
            // démarrage (et après le wizard éventuel via onClose).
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
        // v28.0.12 : "Ouvrir l'OF" ouvre la form mrp.production parente,
        // pas mrp.workorder (qui n'a pas de form view standalone Odoo 19
        // et donne une UI bizarre). On utilise production_id du payload.
        const resId = wo.refurbish_order_id || wo.id;
        const resModel = wo.refurbish_order_id ? "engine.refurbish.order" : "engine.refurbish.operation";
        await this.action.doAction({
            type: "ir.actions.act_window", res_model: resModel,
            res_id: resId, views: [[false, "form"]], target: "current",
        });
    }

    async openPlanningGantt() {
        // Phase 4 (14.69) : ouvre la vue Gantt natif planning Enterprise
        // filtree sur les workcenters de Valorisation (DEMO/METR/SAND/QUAL).
        await this.action.doAction("octavize_check_engine.action_planning_atelier_gantt", {
            additionalContext: {
                search_default_workorder_workcenter: false,
            },
        });
    }
}

export { DashboardDemontage };
