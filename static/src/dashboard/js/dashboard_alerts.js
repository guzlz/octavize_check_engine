/** @odoo-module **/
// Liste des alertes critiques cliquables.

import { Component } from "@odoo/owl";

export class DashboardAlerts extends Component {
    static template = "octavize_check_engine.DashboardAlerts";
    static props = {
        alerts: Array,
        onAlertClick: Function,
    };

    get visibleAlerts() {
        return (this.props.alerts || []).filter(a => a.count > 0);
    }

    select(alert) {
        this.props.onAlertClick(alert);
    }
}
