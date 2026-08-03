/** @odoo-module **/
// Section constructibilite moteur — dashboard Magasin / Commerce.
// Sprint 14.85 (Augustin 2026-05-06) : filtre par sous-catégorie de "Moteurs"
// (chips ME/M9/MA/M4/G9...) au lieu de l'ancienne approche par nom.

import { Component, onWillStart, useState } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";
import { DashboardThresholdsPopup } from "./dashboard_thresholds_popup";

const STORAGE_KEY = "octavize_check_engine.constructibility.activeCategoryId";

export class DashboardConstructibility extends Component {
    static template = "octavize_check_engine.DashboardConstructibility";
    static components = { DashboardThresholdsPopup };
    static props = {
        items: { type: Array, optional: true },
        onAction: Function,
    };

    setup() {
        this.orm = useService("orm");
        // Reprend le filtre persisté (null = "Toutes" sélectionné)
        let initial = null;
        try {
            const raw = window.localStorage.getItem(STORAGE_KEY);
            if (raw && raw !== "null") {
                initial = parseInt(raw, 10) || null;
            }
        } catch (_e) { /* ignore */ }
        this.state = useState({
            thresholdsPopupOpen: false,
            thresholdsPopupMotor: null,
            categories: [],
            activeCategoryId: initial,
        });
        onWillStart(async () => {
            await this._loadCategories();
        });
    }

    async _loadCategories() {
        try {
            const cats = await this.orm.call(
                "engine.dashboard",
                "get_engine_motor_filter_categories",
                [],
            );
            this.state.categories = Array.isArray(cats) ? cats : [];
        } catch (_e) {
            this.state.categories = [];
        }
    }

    get filteredItems() {
        const items = this.props.items || [];
        const catId = this.state.activeCategoryId;
        if (!catId) return items;
        return items.filter(i => i.categ_id === catId);
    }

    get assemblableItems() {
        return this.filteredItems.filter(i => (i.constructible_units || 0) > 0);
    }

    get summary() {
        const items = this.filteredItems;
        const assemblable = items.filter(i => i.is_constructible).length;
        const blocked     = items.filter(i => !i.is_constructible).length;
        const totalUnits  = items.reduce((s, i) => s + (i.constructible_units || 0), 0);
        return { assemblable, blocked, totalUnits, totalSeries: items.length };
    }

    selectCategory(catId) {
        // Toggle : reclick le chip actif → réinitialise sur "Toutes"
        const next = this.state.activeCategoryId === catId ? null : catId;
        this.state.activeCategoryId = next;
        try {
            window.localStorage.setItem(STORAGE_KEY, next === null ? "null" : String(next));
        } catch (_e) { /* ignore */ }
    }

    isCategoryActive(catId) {
        return this.state.activeCategoryId === catId;
    }

    launchReconstruction(item) {
        this.props.onAction({ kind: "launch_reconstruction", product_tmpl_id: item.id });
    }

    editThresholds(item) {
        // Ouvre le popup OWL directement (remplace window.prompt sequentiels).
        this.state.thresholdsPopupMotor = item;
        this.state.thresholdsPopupOpen = true;
    }

    onThresholdsSaved() {
        this.state.thresholdsPopupOpen = false;
        this.state.thresholdsPopupMotor = null;
        // Demande au parent un refresh des donnees.
        this.props.onAction({ kind: "thresholds_saved" });
    }

    onThresholdsClose() {
        this.state.thresholdsPopupOpen = false;
        this.state.thresholdsPopupMotor = null;
    }
}
