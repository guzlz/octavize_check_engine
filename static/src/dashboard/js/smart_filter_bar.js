/** @odoo-module **/
// SmartFilterBar — barre de filtres unifiee pour les sous-dashboards.
//
// Combine :
//   - une barre de recherche optionnelle
//   - un ensemble de "chips" de filtres rapides (presets)
//   - un selecteur de plage de dates optionnel (Aujourd'hui / Semaine / Mois /
//     Personnalise) avec input date_from / date_to
//   - un bouton "Reinitialiser" (visible si au moins un filtre est actif)
//   - un compteur de resultats facultatif
//
// Props :
//   - chips         : [{ id, label, count?, icon? }]
//   - activeChip    : id du chip actif (string)
//   - onChipChange  : (id) => void
//   - searchValue   : string|undefined ; si defini, affiche search input
//   - searchPlaceholder : string
//   - onSearchInput : (value) => void
//   - dateRange     : { preset, date_from, date_to } | null
//   - onDateRange   : ({ preset, date_from, date_to }) => void
//   - resultCount   : int|undefined ; affiche en bas a droite
//   - onReset       : () => void
//
// Les presets de plage de dates :
//   - "today"      : aujourd'hui
//   - "week"       : 7 derniers jours
//   - "month"      : 30 derniers jours
//   - "quarter"    : trimestre courant
//   - "all"        : pas de filtre date
//   - "custom"     : afficher inputs date_from + date_to

import { Component } from "@odoo/owl";

const DATE_PRESETS = [
    { id: "today",   label: "Aujourd'hui" },
    { id: "week",    label: "7 jours" },
    { id: "month",   label: "30 jours" },
    { id: "quarter", label: "Trimestre" },
    { id: "all",     label: "Tout" },
    { id: "custom",  label: "Personnalisé" },
];

class SmartFilterBar extends Component {
    static template = "octavize_check_engine.SmartFilterBar";
    static props = {
        chips: { type: Array, optional: true },
        activeChip: { type: [String, Number], optional: true },
        onChipChange: { type: Function, optional: true },
        searchValue: { type: String, optional: true },
        searchPlaceholder: { type: String, optional: true },
        onSearchInput: { type: Function, optional: true },
        dateRange: { type: Object, optional: true },
        onDateRange: { type: Function, optional: true },
        resultCount: { type: Number, optional: true },
        onReset: { type: Function, optional: true },
    };
    static defaultProps = {
        chips: [],
        searchPlaceholder: "Rechercher…",
    };

    setup() {
        this.datePresets = DATE_PRESETS;
    }

    onChipClick(chipId) {
        if (this.props.onChipChange) this.props.onChipChange(chipId);
    }

    onSearchChange(ev) {
        if (this.props.onSearchInput) this.props.onSearchInput(ev.target.value);
    }

    onDatePresetClick(presetId) {
        if (!this.props.onDateRange) return;
        if (presetId === "custom") {
            this.props.onDateRange({ preset: "custom",
                date_from: (this.props.dateRange && this.props.dateRange.date_from) || "",
                date_to: (this.props.dateRange && this.props.dateRange.date_to) || "" });
            return;
        }
        this.props.onDateRange({ preset: presetId, date_from: "", date_to: "" });
    }

    onDateFromChange(ev) {
        if (!this.props.onDateRange) return;
        this.props.onDateRange({
            preset: "custom",
            date_from: ev.target.value,
            date_to: (this.props.dateRange && this.props.dateRange.date_to) || "",
        });
    }

    onDateToChange(ev) {
        if (!this.props.onDateRange) return;
        this.props.onDateRange({
            preset: "custom",
            date_from: (this.props.dateRange && this.props.dateRange.date_from) || "",
            date_to: ev.target.value,
        });
    }

    onResetClick() {
        if (this.props.onReset) this.props.onReset();
    }

    get activeDatePreset() {
        return (this.props.dateRange && this.props.dateRange.preset) || null;
    }

    get hasActiveFilters() {
        const hasChip = this.props.activeChip && this.props.activeChip !== "all";
        const hasSearch = this.props.searchValue && this.props.searchValue.length > 0;
        const hasDate = this.activeDatePreset && this.activeDatePreset !== "all";
        return Boolean(hasChip || hasSearch || hasDate);
    }
}

export { SmartFilterBar, DATE_PRESETS };
