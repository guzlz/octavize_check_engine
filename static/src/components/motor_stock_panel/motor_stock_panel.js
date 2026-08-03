/** @odoo-module **/
/* v2.13 — Panneau "Stocks prêts à livrer" injecté dans la SearchPanel
 * du kanban engine.dossier. Info-only (pas un filtre).
 * Source : engine.dossier.get_motor_stock_ready_for_delivery() qui
 * agrège stock.quant sur les locations repaired pool par modèle moteur.
 */
import { Component, onWillStart, useState } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";
import { SearchPanel } from "@web/search/search_panel/search_panel";

export class MotorStockPanel extends Component {
    static template = "octavize_check_engine.MotorStockPanel";
    static props = {};

    setup() {
        this.orm = useService("orm");
        this.state = useState({ rows: [], loading: true, searchTerm: "" });
        onWillStart(async () => {
            try {
                this.state.rows = await this.orm.call(
                    "engine.dossier",
                    "get_motor_stock_ready_for_delivery",
                    [],
                );
            } catch (e) {
                console.warn("MotorStockPanel: load failed", e);
                this.state.rows = [];
            }
            this.state.loading = false;
        });
    }

    get filteredRows() {
        const term = (this.state.searchTerm || "").toLowerCase().trim();
        if (!term) {
            return this.state.rows;
        }
        return this.state.rows.filter((r) =>
            (r.name || "").toLowerCase().includes(term)
        );
    }

    get totalQty() {
        return this.filteredRows.reduce((acc, r) => acc + (r.qty || 0), 0);
    }

    onSearchInput(ev) {
        this.state.searchTerm = ev.target.value;
    }
}

// Enregistre MotorStockPanel comme sous-composant de SearchPanel pour que
// l'extension de template (motor_stock_panel.xml) puisse l'instancier.
// Assignation directe (plus stable que patch() sur static components).
SearchPanel.components = {
    ...(SearchPanel.components || {}),
    MotorStockPanel,
};
