/** @odoo-module **/
// Sidebar primaire (88px) — selecteur des 7 espaces metier.
// Refonte 2026-05-02 : passage de 5 a 7 sous-dashboards alignes sur les
// secteurs reels de l'atelier (decision dashboard.md §critique 2026-04-28
// + confirmation Augustin 2026-05-02).
//
// Ordre :
//   1. Commercial   — Vision dossiers + filtres dates
//   2. Demontage    — WO Demontage / Metrologie / Sablage / CQ
//   3. Magasin      — Constructibilite, chariots, planning rectif/assemblage
//   4. Usinage      — WO usinage + planning par operation
//   5. Assemblage   — OF a assembler + en cours
//   6. Logistique   — Receptions + envois (livraisons / retours NO GO)
//   7. Direction    — Overview KPIs cross-services
//
// Mode collapsed sur tablette, bottom-nav sur mobile (cf. SCSS).

import { Component, useState, onWillUnmount } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";

// v38.141 : la roue crantée (logo CHECK) ouvre la page Réglages consolidée
// (Délais par type d'OF + seuils dashboard). Avant : drawer OWL supprimé.
const SETTINGS_ACTION = "octavize_check_engine.action_engine_dashboard_settings";

// Augustin 2026-05-03 (S2bis) : nom de l'event global declenche par
// le bouton refresh de la sidebar primaire. Chaque sub-dashboard ecoute
// cet event au mount et appelle son propre `_fetch()`.
export const FLAT_REFRESH_EVENT = "flat.dashboard.refresh";

// v3.11.2 (2026-05-08) : ajout onglet Planning (service à part entière).
// Le sub-dashboard Planning embarque le planning Odoo natif (planning.planning_action_my_calendar).
// v3.11.3 (2026-05-08) : Planning placé en dernier (retour client).
export const PRIMARY_ITEMS = [
    { id: "commercial", label: "Commerce", icon: "fa-handshake-o", accent: "commercial" },
    { id: "demontage",  label: "Diagnostique",  icon: "fa-wrench",      accent: "demontage" },
    { id: "magasin",    label: "Magasin",    icon: "fa-archive",     accent: "magasin" },
    { id: "usinage",    label: "Rectification",    icon: "fa-cogs",        accent: "usinage" },
    { id: "assemblage", label: "Fabrication", icon: "fa-puzzle-piece", accent: "assemblage" },
    { id: "logistique", label: "Logistique", icon: "fa-truck",  accent: "logistique" },
    { id: "direction_production", label: "R- Prod", icon: "fa-sitemap", accent: "direction-production" },
    // v19.0.33.0.112 (Augustin 2026-05-25) : sub-dashboard Rentabilité
    // DROPPÉ de la sidebar. Le composant DashboardRentabilite est désormais
    // rendu en onglet "Rentabilité" sous le sub-dashboard KPI direction
    // (sub_direction.js) pour éviter le doublon UX.
    { id: "direction",  label: "KPI",  icon: "fa-area-chart",  accent: "direction" },
    { id: "planning",   label: "Planning",   icon: "fa-calendar",   accent: "planning" },
];

class DashboardPrimarySidebar extends Component {
    static template = "octavize_check_engine.DashboardPrimarySidebar";
    static props = {
        activeSubDashboard: { type: String },
        // v19.0.38.178 — ids d'espaces visibles pour le rôle de l'utilisateur
        // (calculés par le shell). Absent/null = tous (filtre désactivé).
        allowedIds: { type: Array, optional: true },
        onSelect: { type: Function },
        notifications: { type: Object, optional: true },
    };

    setup() {
        this.action = useService("action");
        // Augustin 2026-05-03 : etat refresh (bouton bas-gauche).
        this.state = useState({
            lastRefresh: null,
            refreshing: false,
        });
    }

    // v19.0.38.178 — n'affiche que les espaces autorisés par le rôle (filtre
    // piloté par le shell via allowedIds). Getter = réactif si le rôle change.
    get items() {
        const allowed = this.props.allowedIds;
        if (!allowed) {
            return PRIMARY_ITEMS;
        }
        return PRIMARY_ITEMS.filter((i) => allowed.includes(i.id));
    }

    onItemClick(id) {
        this.props.onSelect(id);
    }

    // Augustin 2026-05-03 (S2bis) : declenche un refresh global du
    // sub-dashboard actif via event window. Chaque sub-dashboard ecoute
    // `flat.dashboard.refresh` et appelle son propre `_fetch()`.
    onRefresh() {
        if (this.state.refreshing) return;
        this.state.refreshing = true;
        this.state.lastRefresh = new Date();
        try {
            window.dispatchEvent(new CustomEvent(FLAT_REFRESH_EVENT));
        } catch (e) { /* ignore */ }
        // Reset visuel apres petite anim spin
        setTimeout(() => { this.state.refreshing = false; }, 800);
    }

    get lastRefreshLabel() {
        const d = this.state.lastRefresh;
        if (!d) return "";
        const hh = String(d.getHours()).padStart(2, "0");
        const mm = String(d.getMinutes()).padStart(2, "0");
        return `${hh}:${mm}`;
    }

    onBrandClick() {
        this.action.doAction(SETTINGS_ACTION);
    }

    onBrandKeyDown(ev) {
        if (ev.key === "Enter" || ev.key === " ") {
            ev.preventDefault();
            this.onBrandClick();
        }
    }

    notificationOf(id) {
        return (this.props.notifications && this.props.notifications[id]) || {};
    }

    onItemKeyDown(ev, id) {
        if (ev.key === "Enter" || ev.key === " ") {
            ev.preventDefault();
            this.props.onSelect(id);
        }
    }
}

export { DashboardPrimarySidebar };
