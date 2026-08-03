/** @odoo-module **/
// v3.12.32 (2026-05-10) — Wrapper minimal autour du Gantt natif
// planning.slot pour ajouter un bouton "Valider la planification" en haut.
// Le bouton appelle engine.dossier.action_validate_planification.

import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { Component, onMounted, onWillUnmount, useState } from "@odoo/owl";
import { View } from "@web/views/view";

class DossierPlanificationAction extends Component {
    static template = "octavize_check_engine.DossierPlanification";
    static components = { View };
    static props = { "*": true };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");

        const params = (this.props.action && this.props.action.params) || {};
        const ctx = (this.props.action && this.props.action.context) || {};
        const dossierId = params.dossier_id || ctx.default_dossier_id || ctx.active_id || ctx.focus_dossier_id;

        this.state = useState({
            dossierId: dossierId ? parseInt(dossierId, 10) : null,
            dossierName: params.dossier_name || ctx.dossier_name || "",
            saving: false,
        });

        this._ganttProps = this.state.dossierId ? {
            type: "gantt",
            resModel: "planning.slot",
            domain: [["engine_dossier_id", "=", this.state.dossierId]],
            context: { focus_dossier_id: this.state.dossierId },
            display: { controlPanel: { layoutActions: false } },
        } : null;

        // v3.12.33 : remet le MutationObserver pour highlight les rangées
        // du dossier en cours dans le Gantt (label dossier en vert).
        onMounted(() => {
            this._mutationObserver = new MutationObserver(() => this._highlightRows());
            const host = document.querySelector(".grev-dossier-planif-gantt-host");
            if (host) {
                this._mutationObserver.observe(host, { childList: true, subtree: true });
                this._highlightRows();
            }
        });
        onWillUnmount(() => {
            if (this._mutationObserver) this._mutationObserver.disconnect();
        });
    }

    _highlightRows() {
        const dossierName = this.state.dossierName || "";
        if (!dossierName) return;
        const host = document.querySelector(".grev-dossier-planif-gantt-host");
        if (!host) return;
        const ref = dossierName.split("—")[0].trim();
        const selectors = [
            ".o_gantt_row_header",
            ".o_gantt_row_title",
            ".o_gantt_group_header",
            ".o_gantt_group_title",
            ".o_gantt_row_sidebar",
        ].join(", ");
        host.querySelectorAll(selectors).forEach(h => {
            const text = (h.textContent || "").trim();
            if (text && (text.includes(dossierName) || (ref && text.includes(ref)))) {
                h.classList.add("is-current-dossier");
                const row = h.closest(".o_gantt_row, .o_gantt_row_container, .o_gantt_group");
                if (row) row.classList.add("is-current-dossier-row");
            }
        });
    }

    get ganttProps() { return this._ganttProps; }

    async onValidate() {
        if (!this.state.dossierId) return;
        this.state.saving = true;
        try {
            const result = await this.orm.call(
                "engine.dossier",
                "action_validate_planification",
                [[this.state.dossierId]],
            );
            if (result && result.params) {
                this.notification.add(result.params.message || "Validé.", {
                    type: result.params.type || "success",
                    title: result.params.title,
                });
            }
            try { window.history.back(); }
            catch (e) { this.action.doAction({ type: "ir.actions.act_window_close" }); }
        } catch (e) {
            this.notification.add(e.message || String(e), { type: "danger" });
        } finally {
            this.state.saving = false;
        }
    }

    onBack() {
        try { window.history.back(); }
        catch (e) { this.action.doAction({ type: "ir.actions.act_window_close" }); }
    }
}

registry.category("actions").add(
    "octavize_check_engine.dossier_planification",
    DossierPlanificationAction,
);

export { DossierPlanificationAction };
