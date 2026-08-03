/** @odoo-module **/
// Popup OWL : edition seuils stock (min / max / cible) d'un type de moteur ES.
// Remplace les window.prompt sequentiels.

import { Component, useState } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";

export class DashboardThresholdsPopup extends Component {
    static template = "octavize_check_engine.DashboardThresholdsPopup";
    static props = {
        motorTemplate: Object,
        onSave: Function,
        onClose: Function,
    };

    setup() {
        this.orm = useService("orm");
        this.notification = useService("notification");
        const tmpl = this.props.motorTemplate || {};
        this.state = useState({
            stock_min: Number(tmpl.stock_min || 0),
            stock_max: Number(tmpl.stock_max || 0),
            target_stock: Number(tmpl.target_stock || 0),
            saving: false,
        });
    }

    onInput(field, ev) {
        const raw = ev && ev.target ? ev.target.value : 0;
        const val = parseInt(raw, 10);
        this.state[field] = isNaN(val) ? 0 : val;
    }

    async save() {
        if (this.state.stock_max < this.state.stock_min) {
            this.notification.add("Stock max doit être >= stock min", { type: "danger" });
            return;
        }
        if (this.state.stock_min < 0 || this.state.stock_max < 0 || this.state.target_stock < 0) {
            this.notification.add("Les seuils doivent être positifs", { type: "danger" });
            return;
        }
        this.state.saving = true;
        try {
            await this.orm.call(
                "engine.dashboard",
                "set_engine_stock_thresholds",
                [
                    this.props.motorTemplate.id,
                    this.state.stock_min,
                    this.state.stock_max,
                    this.state.target_stock,
                ],
            );
            this.notification.add("Seuils enregistrés", { type: "success" });
            this.props.onSave();
        } catch (e) {
            this.notification.add("Erreur lors de l'enregistrement", { type: "danger" });
        } finally {
            this.state.saving = false;
        }
    }

    cancel() {
        this.props.onClose();
    }

    onBackdropClick(ev) {
        if (ev && ev.target === ev.currentTarget) {
            this.cancel();
        }
    }
}
