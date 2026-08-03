/** @odoo-module **/
// Sous-dashboard Direction — Tour de controle cross-services.
//
// v19.0.38.118.0 (Augustin 2026-06-07) — Réorganisation en 2 NIVEAUX pour
// densifier (avant : 8 onglets quasi vides côte à côte). 3 onglets de tête,
// chacun avec ses sous-onglets :
//   - Global   : Synthèse (KPIs cross-service consolidés).
//   - Commerce : Ventes · Rentabilité · Carte & BI (commerce et rentabilité
//                sont liés — regroupés ; + carte choroplèthe Europe des ventes).
//   - Atelier  : Diagnostique · Magasin · Rectification · Fabrication · Logistique.
//
// Le backend (_get_direction_payload) renvoie toujours le dict `tabs` par
// service ; on ne fait que regrouper la navigation. Rentabilité et Carte sont
// délégués à des composants dédiés (DashboardRentabilite / DashboardEuropeMap).
//
// Click-through : chaque tuile cliquable ouvre la vue correspondante filtrée.

import { useService } from "@web/core/utils/hooks";
import { Component, onWillStart, useState } from "@odoo/owl";

import { StatCard } from "./stat_card";
import { SmartFilterBar } from "./smart_filter_bar";
import { SectionHeader } from "./section_header";
import { useDashboardRefresh } from "./use_dashboard_refresh";
import { DashboardRentabilite } from "./sub_rentabilite";
import { DashboardEuropeMap } from "./europe_map";

const TOP_KEY = "octavize_check_engine.direction.activeTop";
const SUB_KEY = "octavize_check_engine.direction.activeSub";
const VENTES_PERIOD_KEY = "octavize_check_engine.direction.ventesPeriod";
const VALID_PERIODS = ["month", "quarter", "year", "all"];

// v19.0.38.121.0 (Augustin) — onglet « Global » retiré (jugé inutile : ses KPI
// sont couverts par Commerce et Atelier). Tête = Commerce · Atelier.
const TOP_TABS = [
    {
        id: "commerce", label: "Commerce", icon: "fa-handshake-o",
        subs: [
            { id: "commercial", label: "Ventes", icon: "fa-shopping-cart" },
            { id: "rentabilite", label: "Rentabilité", icon: "fa-line-chart" },
            { id: "bi", label: "Carte & BI", icon: "fa-map-o" },
        ],
    },
    {
        id: "atelier", label: "Atelier", icon: "fa-industry",
        subs: [
            { id: "demontage", label: "Diagnostique", icon: "fa-wrench" },
            { id: "magasin", label: "Magasin", icon: "fa-archive" },
            { id: "usinage", label: "Rectification", icon: "fa-cogs" },
            { id: "assemblage", label: "Fabrication", icon: "fa-puzzle-piece" },
            { id: "logistique", label: "Logistique", icon: "fa-truck" },
        ],
    },
];

class DashboardDirection extends Component {
    static template = "octavize_check_engine.DashboardDirection";
    static components = {
        StatCard, SmartFilterBar, SectionHeader, DashboardRentabilite, DashboardEuropeMap,
    };
    static props = { "*": true };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");

        const top = this._loadTop();
        this.state = useState({
            loading: true,
            error: null,
            data: null,
            activeTop: top,
            activeSub: this._loadSub(top),
            ventesPeriod: this._loadVentesPeriod(),
        });

        onWillStart(async () => { await this._fetch(); });
        useDashboardRefresh(() => this._fetch());
    }

    _topDef(id) {
        return TOP_TABS.find((t) => t.id === id) || TOP_TABS[0];
    }

    _loadTop() {
        try {
            const raw = window.localStorage.getItem(TOP_KEY);
            if (raw && TOP_TABS.some((t) => t.id === raw)) return raw;
        } catch (e) { /* ignore */ }
        return "global";
    }

    _loadSub(top) {
        const def = this._topDef(top);
        try {
            const raw = window.localStorage.getItem(SUB_KEY);
            if (raw && def.subs.some((s) => s.id === raw)) return raw;
        } catch (e) { /* ignore */ }
        return def.subs[0].id;
    }

    _persist() {
        try {
            window.localStorage.setItem(TOP_KEY, this.state.activeTop);
            window.localStorage.setItem(SUB_KEY, this.state.activeSub);
        } catch (e) { /* ignore */ }
    }

    _loadVentesPeriod() {
        try {
            const raw = window.localStorage.getItem(VENTES_PERIOD_KEY);
            if (raw && VALID_PERIODS.includes(raw)) return raw;
        } catch (e) { /* ignore */ }
        return "month";
    }

    async _fetch() {
        this.state.loading = true;
        this.state.error = null;
        try {
            this.state.data = await this.orm.call(
                "engine.dashboard",
                "get_sub_dashboard_payload",
                ["direction", { ventes_period: this.state.ventesPeriod }],
            );
        } catch (e) {
            this.state.error = "Données indisponibles";
            this.state.data = null;
        } finally {
            this.state.loading = false;
        }
    }

    onTopChange(topId) {
        const def = TOP_TABS.find((t) => t.id === topId);
        if (!def) return;
        this.state.activeTop = topId;
        // Repart sur le 1er sous-onglet du groupe sélectionné.
        this.state.activeSub = def.subs[0].id;
        this._persist();
    }

    onSubChange(subId) {
        const def = this._topDef(this.state.activeTop);
        if (!def.subs.some((s) => s.id === subId)) return;
        this.state.activeSub = subId;
        this._persist();
    }

    onVentesPeriodChange(periodId) {
        if (!VALID_PERIODS.includes(periodId) || periodId === this.state.ventesPeriod) {
            return;
        }
        this.state.ventesPeriod = periodId;
        try { window.localStorage.setItem(VENTES_PERIOD_KEY, periodId); } catch (e) { /* ignore */ }
        this._fetch();
    }

    get periodChips() {
        return [
            { id: "month", label: "Ce mois", icon: "fa-calendar" },
            { id: "quarter", label: "Ce trimestre", icon: "fa-calendar-o" },
            { id: "year", label: "Cette année", icon: "fa-calendar-check-o" },
            { id: "all", label: "Tout", icon: "fa-infinity" },
        ];
    }

    get topChips() {
        return TOP_TABS.map((t) => ({ id: t.id, label: t.label, icon: t.icon }));
    }

    get subChips() {
        return this._topDef(this.state.activeTop).subs.map(
            (s) => ({ id: s.id, label: s.label, icon: s.icon })
        );
    }

    get showSubBar() {
        return this._topDef(this.state.activeTop).subs.length > 1;
    }

    tilesForTab(tabId) {
        const data = this.state.data || {};
        return (data.tabs && data.tabs[tabId]) || [];
    }

    get ventes() {
        return (this.state.data && this.state.data.ventes) || {
            ca_mois: 0, ca_annee: 0, count_mois: 0, count_annee: 0,
            by_vendor: [], by_country: [],
        };
    }

    async onTileClick(tile) {
        if (!tile || !tile.action) return;
        try {
            await this.action.doAction(tile.action);
        } catch (e) { /* ignore */ }
    }
}

export { DashboardDirection };
