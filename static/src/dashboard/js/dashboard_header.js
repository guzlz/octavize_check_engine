/** @odoo-module **/
// Dashboard header : titre + recherche + scan + nouveau + filtre conseiller.
// Augustin 2026-05-03 : roulette settings deplacee sur le logo FLAT (sidebar).

import { Component, useState, onWillStart, useExternalListener } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";

export class DashboardHeader extends Component {
    static template = "octavize_check_engine.DashboardHeader";
    static props = {
        searchQuery: String,
        searchResults: Array,
        searchOpen: Boolean,
        onSearchInput: Function,
        onSearchResult: Function,
        onScanOpen: Function,
        onNewDossier: Function,
        onRefresh: Function,
        onAdvisorChange: { type: Function, optional: true },
        selectedAdvisor: { optional: true },
        lastRefresh: { type: String, optional: true },
        loading: Boolean,
    };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({
            newOpen: false,
            advisorOpen: false,
            advisors: [],
            currentUserId: null,
        });

        // v3.25-q : close dropdowns au click extérieur (UX standard).
        useExternalListener(window, "click", (ev) => {
            const t = ev.target;
            if (this.state.newOpen && !t.closest(".grev-dash-new-wrapper")) {
                this.state.newOpen = false;
            }
            if (this.state.advisorOpen && !t.closest(".grev-dash-advisor-wrapper")) {
                this.state.advisorOpen = false;
            }
        });

        onWillStart(async () => {
            try {
                const userSvc = this.env.services.user;
                if (userSvc && userSvc.userId) {
                    this.state.currentUserId = userSvc.userId;
                }
            } catch (e) { /* ignore */ }
            try {
                this.state.advisors = await this.orm.searchRead(
                    "res.users",
                    [["share", "=", false], ["active", "=", true]],
                    ["id", "name"],
                    { limit: 50, order: "name asc" },
                );
            } catch (e) {
                this.state.advisors = [];
            }
        });
    }

    onSearchKeyup(ev) {
        const value = ev && ev.target ? ev.target.value : "";
        this.props.onSearchInput(value);
    }

    onSearchFocus(ev) {
        if (this.props.searchResults && this.props.searchResults.length) {
            // re-open dropdown if already have results
            this.props.onSearchInput(ev.target.value || this.props.searchQuery);
        }
    }

    selectResult(item) {
        this.props.onSearchResult(item);
    }

    toggleNew() {
        this.state.newOpen = !this.state.newOpen;
        if (this.state.newOpen) this.state.advisorOpen = false;
    }

    pickNew(type) {
        this.state.newOpen = false;
        this.props.onNewDossier(type);
    }

    toggleAdvisor() {
        this.state.advisorOpen = !this.state.advisorOpen;
        if (this.state.advisorOpen) this.state.newOpen = false;
    }

    pickAdvisor(value) {
        this.state.advisorOpen = false;
        if (this.props.onAdvisorChange) {
            this.props.onAdvisorChange(value);
        }
    }

    get advisorLabel() {
        const v = this.props.selectedAdvisor;
        if (!v) return "Tous les dossiers";
        if (v === "me") return "Mes dossiers";
        const found = this.state.advisors.find(a => a.id === v);
        return found ? found.name : "Conseiller";
    }

    async openGantt() {
        // v3.11.7 : pointe vers le planning Odoo natif (Enterprise) au lieu
        // du planning OF custom — retours client 2026-05-08.
        try {
            await this.action.doAction("octavize_check_engine.action_planning_atelier_gantt");
        } catch (e) {
            console.error("Gantt action failed", e);
        }
    }

    // v19.0.32.0.2 — Boutons d'accès direct aux devis/factures CHECK ENGINE
    // depuis le dashboard commerce (retour client : visibilité immédiate
    // sur tout l'historique commercial de l'atelier moteur).
    async openCheckEngineQuotes() {
        await this._openCheckEngineDocs({
            res_model: "sale.order",
            name: _t("Devis CHECK ENGINE"),
            domain: [["company_id.name", "=", "CHECK ENGINE"]],
            views: [[false, "list"], [false, "form"]],
        });
    }

    async openCheckEngineInvoices() {
        await this._openCheckEngineDocs({
            res_model: "account.move",
            name: _t("Factures CHECK ENGINE"),
            domain: [
                ["company_id.name", "=", "CHECK ENGINE"],
                ["move_type", "in", ["out_invoice", "out_refund"]],
            ],
            views: [[false, "list"], [false, "form"]],
        });
    }

    async _openCheckEngineDocs(action) {
        try {
            await this.action.doAction({
                type: "ir.actions.act_window",
                view_mode: "list,form",
                target: "current",
                ...action,
            });
        } catch (e) {
            console.error("openCheckEngineDocs failed", e);
        }
    }
}
