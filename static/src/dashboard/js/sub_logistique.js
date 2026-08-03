/** @odoo-module **/
// Sous-dashboard Logistique — receptions moteurs / pieces fournisseurs
// + envois (livraisons moteurs reconditionnes + retours NO GO).
//
// Refonte 2026-05-02 : remplace l'ancien sub_reception (decision Augustin
// dashboard.md §critique : ajouter envois sortants).

import { useService } from "@web/core/utils/hooks";
import { Component, onWillStart, useState } from "@odoo/owl";

import { StatCard } from "./stat_card";
import { SmartFilterBar } from "./smart_filter_bar";
import { ActionPill } from "./action_pill";
import { SectionHeader } from "./section_header";
import { EmptyState } from "./empty_state";
import { UnreadDot } from "./unread_dot";
import { useDashboardRefresh } from "./use_dashboard_refresh";

const FILTER_KEY = "octavize_check_engine.logistique.filter";
// v3.11.13 (2026-05-09) : refonte chips Logistique alignée brief client.
// Mapping : envois split en `a_livrer` (en attente de départ) + `expedition_en_cours` (transit).
const VALID_FILTERS = ["a_recevoir", "a_livrer", "expedition_en_cours"];
const DEFAULT_FILTER = "a_recevoir";

const STATE_LABELS = {
    draft: "Brouillon",
    confirmed: "Confirmé",
    assigned: "Prêt",
    waiting: "En attente",
    partially_available: "Partiel",
    done: "Fait",
    cancel: "Annulé",
};

const STATE_BADGES = {
    draft: "text-bg-secondary",
    confirmed: "text-bg-warning",
    assigned: "text-bg-primary",
    waiting: "text-bg-secondary",
    partially_available: "text-bg-info",
    done: "text-bg-success",
    cancel: "text-bg-danger",
};

class DashboardLogistique extends Component {
    static template = "octavize_check_engine.DashboardLogistique";
    static components = { StatCard, SmartFilterBar, ActionPill, SectionHeader, EmptyState, UnreadDot };
    static props = { "*": true };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");

        this.state = useState({
            loading: true,
            error: null,
            data: null,
            filter: this._loadFilter(),
            // Augustin 2026-05-03 (S7) : filtre période (dates)
            dateRange: { preset: "all", date_from: "", date_to: "" },
        });

        onWillStart(async () => { await this._fetch();

 });

        // Augustin 2026-05-03 (S2bis) : ecoute le refresh global
        useDashboardRefresh(() => this._fetch());
    }

    _loadFilter() {
        try {
            const raw = window.localStorage.getItem(FILTER_KEY);
            if (raw && VALID_FILTERS.includes(raw)) return raw;
        } catch (e) {/* ignore */}
        return DEFAULT_FILTER;
    }

    _persistFilter(f) {
        try { window.localStorage.setItem(FILTER_KEY, f); } catch (e) {/* ignore */}
    }

    async _fetch() {
        this.state.loading = true;
        this.state.error = null;
        try {
            this.state.data = await this.orm.call(
                "engine.dashboard",
                "get_sub_dashboard_payload",
                ["logistique", {
                    filter: this.state.filter,
                    date_range: this.state.dateRange,
                }],
            );
        } catch (e) {
            this.state.error = "Données indisponibles";
            this.state.data = null;
        } finally {
            this.state.loading = false;
        }
    }

    // Augustin 2026-05-31 : une pastille de carte ne disparaît QUE lorsqu'on
    // clique sur la carte (ouverture du transfert). Plus d'auto-mark au timer.
    async _markPickingRead(pickingId) {
        if (!pickingId) return;
        try {
            await this.orm.call(
                "engine.dashboard", "mark_elements_read",
                [[{ model: "stock.picking", id: pickingId }]],
            );
        } catch (e) { /* ignore */ }
        const data = this.state.data || {};
        // v19.0.38.282.0 — pieces_a_recevoir retiré (réception fournisseurs déplacée
        // vers le dashboard Magasin).
        for (const list of [data.moteurs_a_recevoir,
                            data.envois_a_livrer, data.envois_en_cours, data.envois]) {
            for (const p of (list || [])) { if (p && p.id === pickingId) p.unread = false; }
        }
    }

    onFilterChange(filterId) {
        if (!VALID_FILTERS.includes(filterId)) return;
        this.state.filter = filterId;
        this._persistFilter(filterId);
        // v19.0.38.252.0 — marque le sous-onglet lu (jamais fait avant :
        // pastille collée). Même pattern que sub_demontage.
        if (this.props.onMarkRead) {
            this.props.onMarkRead(`logistique.${filterId}`);
        }
        this._fetch();
    }

    // Augustin 2026-05-03 (S7) : callback dateRange SmartFilterBar
    onDateRangeChange(dr) {
        this.state.dateRange = dr || { preset: "all", date_from: "", date_to: "" };
        this._fetch();
    }

    _notificationForFilter(filterId) {
        return (this.props.notifications && this.props.notifications[filterId]) || {};
    }

    get filterChips() {
        return [
            { id: "a_recevoir",          label: "À réceptionner",      icon: "fa-download" },
            { id: "a_livrer",            label: "À livrer",            icon: "fa-upload" },
            { id: "expedition_en_cours", label: "Expédition en cours", icon: "fa-truck" },
        ].map((chip) => {
            const notif = this._notificationForFilter(chip.id);
            return { ...chip, unread: notif.unread, unreadCount: notif.item_count || notif.count };
        });
    }

    get kpis() { return (this.state.data && this.state.data.kpis) || {}; }
    get moteursARecevoir() { return (this.state.data && this.state.data.moteurs_a_recevoir) || []; }
    // v19.0.38.282.0 — getter piecesARecevoir RETIRÉ (réception fournisseurs
    // déplacée vers le dashboard Magasin).
    // v3.11.13 (2026-05-09) : 2 buckets séparés pour A livrer / Expédition en cours.
    get envoisALivrer() { return (this.state.data && this.state.data.envois_a_livrer) || []; }
    get envoisEnCours() { return (this.state.data && this.state.data.envois_en_cours) || []; }
    // v19.0.38.165.0 (Augustin 2026-06-08) : « À livrer » splité moteur vs pièces.
    get envoisALivrerMoteurs() { return (this.state.data && this.state.data.envois_a_livrer_moteurs) || []; }
    get envoisALivrerPieces() { return (this.state.data && this.state.data.envois_a_livrer_pieces) || []; }
    // Compat : ancien getter, conservé pour ne pas casser un t-if encore actif.
    get envois() { return (this.state.data && this.state.data.envois) || []; }

    // v19.0.38.163.0 (Augustin 2026-06-08) : onReceiveEngine retiré. La
    // réception naît toujours d'un dossier (« Planifier la réception ») ;
    // le wizard unifié nu (sans picking) était un cul-de-sac (picking_id
    // required + invisible → UserError « Aucun picking de réception lié »).
    // On réceptionne désormais en cliquant la carte du picking (openPicking).

    async openPicking(picking) {
        await this._markPickingRead(picking.id);
        await this.action.doAction({
            type: "ir.actions.act_window", res_model: "stock.picking",
            res_id: picking.id, views: [[false, "form"]], target: "current",
        });
    }

    async validatePicking(picking) {
        try {
            const result = await this.orm.call("stock.picking", "button_validate", [picking.id]);
            // v19.0.37.33.0 : button_validate peut renvoyer une action wizard
            // (transfert immédiat / backorder). On la PROPAGE au lieu d'afficher
            // un faux "Validé" — avant, l'écran disait succès sans expédition.
            if (result && typeof result === "object" && (result.type || result.res_model)) {
                await this.action.doAction(result, { onClose: () => this._fetch() });
                return;
            }
            this.notification.add(`Validé : ${picking.name}`, { type: "success" });
            await this._fetch();
        } catch (e) {
            this.notification.add(`Validation impossible : ${e.message || e}`, { type: "danger" });
        }
    }

    formatDate(dateStr) {
        if (!dateStr) return "—";
        try {
            return new Date(dateStr.replace(" ", "T")).toLocaleDateString("fr-FR");
        } catch (e) { return dateStr; }
    }

    isLate(dateStr) {
        if (!dateStr) return false;
        const today = new Date();
        today.setHours(0, 0, 0, 0);
        return new Date(dateStr) < today;
    }

    stateLabel(state) { return STATE_LABELS[state] || state; }
    stateBadge(state) { return STATE_BADGES[state] || "text-bg-secondary"; }
}

export { DashboardLogistique };
