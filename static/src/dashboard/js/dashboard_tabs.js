/** @odoo-module **/
// Barre d'onglets avec compteurs.

import { Component } from "@odoo/owl";

export class DashboardTabs extends Component {
    static template = "octavize_check_engine.DashboardTabs";
    static props = {
        tabs: Array,
        activeTab: String,
        counts: Object,
        onTabChange: Function,
        notifications: { type: Object, optional: true },
        scopePrefix: { type: String, optional: true },
    };

    countOf(tabId) {
        const c = this.props.counts || {};
        return c[tabId] || 0;
    }

    select(tabId) {
        this.props.onTabChange(tabId);
    }

    notificationOf(tabId) {
        return (this.props.notifications && this.props.notifications[tabId]) || {};
    }

}
