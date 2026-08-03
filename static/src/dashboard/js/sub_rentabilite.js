/** @odoo-module **/
// Sub-dashboard Rentabilité — v19.0.30.0.19 Sprint Costing E2E Phase 4.
//
// Vue analytique destinée au directeur de production et à la direction
// générale. Affiche le coût (matières + main d'œuvre) et la marge par
// moteur reconditionné (clef pivot lot_producing_id = lot_id du dossier).
//
// Pas de rapport PDF — uniquement vue UI. Source data :
// engine_dashboard._get_rentabilite_payload qui agrège les computed
// fields production_material_cost / production_labor_cost /
// production_real_cost / production_invoiced_amount / production_margin
// portés par engine.dossier.
//
// Périmètre : dossiers livrés (date_delivery posée), filtrés par
// période (mois / trimestre / année / tout) et par type d'OF.

import { useService } from "@web/core/utils/hooks";
import { Component, onWillStart, useState } from "@odoo/owl";

import { StatCard } from "./stat_card";
import { SmartFilterBar } from "./smart_filter_bar";
import { SectionHeader } from "./section_header";
import { EmptyState } from "./empty_state";
import { useDashboardRefresh } from "./use_dashboard_refresh";

const PERIOD_KEY = "octavize_check_engine.rentabilite.period";
const TYPE_OF_KEY = "octavize_check_engine.rentabilite.type_OF";
const VALID_PERIODS = ["month", "quarter", "year", "all"];
const DEFAULT_PERIOD = "month";

class DashboardRentabilite extends Component {
    static template = "octavize_check_engine.DashboardRentabilite";
    static components = { StatCard, SmartFilterBar, SectionHeader, EmptyState };
    static props = { "*": true };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");

        this.state = useState({
            loading: true,
            error: null,
            data: null,
            period: this._loadPeriod(),
            typeOf: this._loadTypeOf(),
        });
        this._fetchSeq = 0;

        onWillStart(async () => { await this._fetch(); });

        useDashboardRefresh(() => this._fetch());
    }

    _loadPeriod() {
        try {
            const raw = window.localStorage.getItem(PERIOD_KEY);
            if (raw && VALID_PERIODS.includes(raw)) return raw;
        } catch (e) { /* ignore */ }
        return DEFAULT_PERIOD;
    }

    _persistPeriod(p) {
        try { window.localStorage.setItem(PERIOD_KEY, p); } catch (e) { /* ignore */ }
    }

    _loadTypeOf() {
        try {
            const raw = window.localStorage.getItem(TYPE_OF_KEY);
            if (raw) return raw;
        } catch (e) { /* ignore */ }
        return "";
    }

    _persistTypeOf(t) {
        try { window.localStorage.setItem(TYPE_OF_KEY, t || ""); } catch (e) { /* ignore */ }
    }

    async _fetch() {
        const seq = ++this._fetchSeq;
        this.state.loading = true;
        this.state.error = null;
        try {
            const data = await this.orm.call(
                "engine.dashboard",
                "get_sub_dashboard_payload",
                ["rentabilite", {
                    period: this.state.period,
                    type_OF: this.state.typeOf || null,
                }],
            );
            if (seq !== this._fetchSeq) return;
            this.state.data = data || {};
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

    onPeriodChange(periodId) {
        if (!VALID_PERIODS.includes(periodId)) return;
        if (periodId === this.state.period) return;
        this.state.period = periodId;
        this._persistPeriod(periodId);
        this._fetch();
    }

    onTypeOfChange(typeId) {
        const next = typeId === this.state.typeOf ? "" : (typeId || "");
        this.state.typeOf = next;
        this._persistTypeOf(next);
        this._fetch();
    }

    get periodChips() {
        return [
            { id: "month",   label: "Ce mois",      icon: "fa-calendar" },
            { id: "quarter", label: "Ce trimestre", icon: "fa-calendar-o" },
            { id: "year",    label: "Cette année",  icon: "fa-calendar-check-o" },
            { id: "all",     label: "Tout",         icon: "fa-infinity" },
        ];
    }

    get typeOfChips() {
        const opts = (this.state.data && this.state.data.filters
            && this.state.data.filters.type_of_options) || [];
        return opts.map(o => ({ id: o.id, label: o.label }));
    }

    get kpis() {
        return (this.state.data && this.state.data.kpis) || {};
    }

    // v19.0.38.117.0 — Coût moyen par type de flux (Matching / ES / Usinage /
    // Garantie). Comparaison transversale, indépendante du filtre Type d'OF.
    get byFlow() {
        return (this.state.data && this.state.data.by_flow) || [];
    }

    get rows() {
        return (this.state.data && this.state.data.rows) || [];
    }

    // v19.0.38.118.0 — Top 5 par SÉRIE MOTEUR (pas par dossier).
    get topSeries() {
        return (this.state.data && this.state.data.top_series) || [];
    }

    // Formatage monétaire compatible navigateurs modernes.
    fmtMoney(value) {
        const n = Number(value || 0);
        try {
            return new Intl.NumberFormat("fr-FR", {
                style: "currency",
                currency: "EUR",
                maximumFractionDigits: 0,
            }).format(n);
        } catch (e) {
            return Math.round(n).toString() + " €";
        }
    }

    fmtPct(value) {
        const n = Number(value || 0);
        return n.toFixed(1) + " %";
    }

    marginSignal(margin) {
        const n = Number(margin || 0);
        if (n > 0) return "good";
        if (n < 0) return "danger";
        return "neutral";
    }

    async openDossier(row) {
        if (!row || !row.id) return;
        await this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "engine.dossier",
            res_id: row.id,
            views: [[false, "form"]],
            target: "current",
        });
    }
}

export { DashboardRentabilite };
