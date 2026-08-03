/** @odoo-module **/
// Bandeau KPI : 4-6 tuiles selon onglet.

import { Component } from "@odoo/owl";

const KPI_CONFIG = {
    general: [
        { key: "total_active",      label: "Total actifs",        icon: "fa-folder-open",   color: "neutral" },
        { key: "delai_on_track",      label: "Dans les temps",              icon: "fa-check-circle",  color: "success" },
        { key: "delai_warning",       label: "A surveiller",          icon: "fa-exclamation",   color: "warning" },
        { key: "delai_overdue",       label: "En retard",         icon: "fa-times-circle",  color: "danger"  },
        { key: "delivered_last_7d", label: "Livrés (7j)",         icon: "fa-truck",         color: "info"    },
        { key: "awaiting_go_client",label: "Attente GO client",   icon: "fa-hourglass-half",color: "muted"   },
    ],
    matching: [
        { key: "total_active",      label: "Total Matching",      icon: "fa-folder-open",   color: "matching" },
        { key: "delai_on_track",      label: "Dans les temps",              icon: "fa-check-circle",  color: "success" },
        { key: "delai_warning",       label: "A surveiller",          icon: "fa-exclamation",   color: "warning" },
        { key: "delai_overdue",       label: "En retard",         icon: "fa-times-circle",  color: "danger"  },
    ],
    es: [
        { key: "total_active",      label: "Total ES",            icon: "fa-folder-open",   color: "es" },
        { key: "delai_on_track",      label: "Dans les temps",              icon: "fa-check-circle",  color: "success" },
        { key: "delai_warning",       label: "A surveiller",          icon: "fa-exclamation",   color: "warning" },
        { key: "delai_overdue",       label: "En retard",         icon: "fa-times-circle",  color: "danger"  },
    ],
    usinage: [
        { key: "total_active",      label: "Total Rectification",       icon: "fa-folder-open",   color: "usinage" },
        { key: "delai_on_track",      label: "Dans les temps",              icon: "fa-check-circle",  color: "success" },
        { key: "delai_warning",       label: "A surveiller",          icon: "fa-exclamation",   color: "warning" },
        { key: "delai_overdue",       label: "En retard",         icon: "fa-times-circle",  color: "danger"  },
    ],
    garantie: [
        { key: "total_active",      label: "Total Garantie",      icon: "fa-folder-open",   color: "garantie" },
        { key: "delai_on_track",      label: "Dans les temps",              icon: "fa-check-circle",  color: "success" },
        { key: "delai_warning",       label: "A surveiller",          icon: "fa-exclamation",   color: "warning" },
        { key: "delai_overdue",       label: "En retard",         icon: "fa-times-circle",  color: "danger"  },
    ],
};

export class DashboardKpis extends Component {
    static template = "octavize_check_engine.DashboardKpis";
    static props = {
        tab: String,
        kpis: Object,
        stageBuckets: { type: Object, optional: true },
    };

    get tiles() {
        return KPI_CONFIG[this.props.tab] || KPI_CONFIG.general;
    }

    valueOf(key) {
        const k = this.props.kpis || {};
        return k[key] || 0;
    }
}
