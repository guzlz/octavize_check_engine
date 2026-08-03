/** @odoo-module **/
// Sidebar adaptative (pays / moteurs / couverture).

import { Component, useState } from "@odoo/owl";

export class DashboardSidebar extends Component {
    static template = "octavize_check_engine.DashboardSidebar";
    static props = {
        sidebar: { type: Object, optional: true },
        tab: String,
        filters: Object,
        onFilter: Function,
    };

    setup() {
        // v3.11.7 (2026-05-08) : barre de recherche locale pour filtrer la
        // liste des items sidebar (mode motors et country) — retour client.
        this.state = useState({ searchQuery: "" });
        this.onSearchInput = this.onSearchInput.bind(this);
        this.onSearchClear = this.onSearchClear.bind(this);
    }

    onSearchInput(ev) {
        this.state.searchQuery = (ev.target.value || "").trim();
    }

    onSearchClear() {
        this.state.searchQuery = "";
    }

    get items() {
        return (this.props.sidebar && this.props.sidebar.items) || [];
    }

    get filteredItems() {
        const q = (this.state.searchQuery || "").toLowerCase();
        if (!q) return this.items;
        return this.items.filter(item =>
            (item.name || "").toLowerCase().includes(q)
        );
    }

    // v3.11.9 (2026-05-09) : Pays additionnels (filtre cumulatif sur Matching/ES).
    get countries() {
        return (this.props.sidebar && this.props.sidebar.countries) || [];
    }

    get filteredCountries() {
        const q = (this.state.searchQuery || "").toLowerCase();
        if (!q) return this.countries;
        return this.countries.filter(c => (c.name || "").toLowerCase().includes(q));
    }

    isCountryActive(country) {
        const f = this.props.filters[this.props.tab] || {};
        return (f.country_ids || []).includes(country.id);
    }

    toggleCountry(country) {
        this.props.onFilter({ kind: "country", id: country.id });
    }

    get mode() {
        return this.props.sidebar && this.props.sidebar.mode;
    }

    isActive(item) {
        const tab = this.props.tab;
        const f = this.props.filters[tab] || {};
        // v3.11.8 : "motors_simple" = sidebar Matching (filtre motor_template_id).
        if (this.mode === "motors" || this.mode === "motors_simple") {
            return f.motor_template_id === item.id;
        }
        return (f.country_ids || []).includes(item.id);
    }

    toggle(item) {
        this.props.onFilter(item);
    }

    get coverageOptions() {
        return [
            { id: "full",    label: "Totale" },
            { id: "partial", label: "Partielle" },
            { id: "none",    label: "Hors garantie" },
            { id: "pending", label: "En attente décision" },
        ];
    }

    isCoverageActive(opt) {
        const f = this.props.filters.garantie || {};
        return f.coverage === opt.id;
    }

    toggleCoverage(opt) {
        this.props.onFilter({ kind: "coverage", id: opt.id });
    }

    motorColorClass(item) {
        return "motor-color-" + (item.color || "muted");
    }
}
