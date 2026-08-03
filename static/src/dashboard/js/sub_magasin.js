/** @odoo-module **/
// Sous-dashboard MAGASINIER — refonte Inc 5 (Augustin 2026-06-09).
//
// Remplace l'écran « une seule section Achats » par les worklists réelles du
// magasinier (modèle owner, SANS chariot logiciel), en ordre d'importance des
// besoins (v19.0.38.226.0) :
//   - « Transferts entrants » : pièces qui arrivent au magasin (réception après
//     sablage, rangement, ES) — ouvrir le picking, scanner/saisir, valider ;
//   - « Transferts sortants » : pièces à fournir à l'atelier (zone créée dès le
//     besoin) ou à mettre au rebut — même geste natif ;
//   - « Mon stock » : ce que le magasinier a physiquement au magasin (réponse
//     directe à « qu'est-ce que j'ai chez moi ») ;
//   - « Achats » : vue Odoo native « Demandes de prix » (purchase.order).
//
// Cadrage : le magasinier NE réceptionne PAS (réception = 100 % Logistique).
//
// Historique : les onglets Constructibilité / Vue d'ensemble / Chariots /
// Réassort (et tout le code ES-cards / chariot kanban) sont SUPPRIMÉS — la
// constructibilité et le réassort relèvent du R-Prod, les chariots sont droppés.

import { useService } from "@web/core/utils/hooks";
import { Component, onWillStart, useState } from "@odoo/owl";

// v19.0.38.177.0 — SmartFilterBar (comme TOUS les autres sous-dashboards :
// Dir. prod / Logistique / Direction / Rentabilité) au lieu de DashboardTabs
// (réservé au dashboard principal) : les onglets magasin avaient le style
// « boutons gris » au lieu des chips du reste du dashboard.
import { SmartFilterBar } from "./smart_filter_bar";
import { SectionHeader } from "./section_header";
import { EmptyState } from "./empty_state";
import { ActionPill } from "./action_pill";
import { useDashboardRefresh } from "./use_dashboard_refresh";
// Vue Odoo NATIVE encastrée (purchase.order) pour l'onglet Achats.
import { View } from "@web/views/view";

const FILTER_KEY = "octavize_check_engine.magasin.tab";
// v19.0.38.226.0 (Augustin) — ordre par importance des besoins du magasinier.
// v19.0.38.273.3 — onglet « À ranger » SUPPRIMÉ : le rangement étagère passe par
// le transfert standard (Transferts entrants) + putaway natif (règles admin).
// v19.0.38.282.0 (Augustin) — onglet « Réception fournisseurs » AJOUTÉ (rapatrié
// du dashboard Logistique) : le magasin réceptionne les pièces achetées.
const VALID_TABS = [
    "reception_fournisseurs", "transferts_entrants", "transferts_sortants",
    "mon_stock", "achats",
];
const DEFAULT_TAB = "reception_fournisseurs";

class DashboardMagasin extends Component {
    static template = "octavize_check_engine.DashboardMagasin";
    static components = { SmartFilterBar, SectionHeader, EmptyState, ActionPill, View };
    static props = {
        notifications: { type: Object, optional: true },
        onMarkRead: { type: Function, optional: true },
        "*": true,
    };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");

        this.state = useState({
            activeTab: this._loadTab(),
            loading: true,
            error: null,
            data: null,
            // action native « Demandes de prix » chargée (résolue au démarrage).
            rfqReady: false,
        });
        this._fetchSeq = 0;
        // Cache par onglet (affichage instantané au retour, refetch sur MAJ/action).
        this._tabCache = {};

        onWillStart(async () => {
            await this._fetch();
            await this._loadRfqAction();
        });

        useDashboardRefresh(() => { this._tabCache = {}; this._fetch(); });
    }

    // --- Onglet : persistance + bascule -------------------------------------
    _loadTab() {
        try {
            const raw = window.localStorage.getItem(FILTER_KEY);
            if (raw && VALID_TABS.includes(raw)) return raw;
        } catch (e) { /* ignore */ }
        return DEFAULT_TAB;
    }

    _persistTab(tab) {
        try { window.localStorage.setItem(FILTER_KEY, tab); } catch (e) { /* ignore */ }
    }

    onTabChange(tabId) {
        if (!VALID_TABS.includes(tabId) || tabId === this.state.activeTab) return;
        this.state.activeTab = tabId;
        this._persistTab(tabId);
        // v19.0.38.252.0 — marque le sous-onglet lu (le composant ne le faisait
        // JAMAIS : pastilles magasin collées). Même pattern que sub_demontage.
        if (this.props.onMarkRead) {
            this.props.onMarkRead(`magasin.${tabId}`);
        }
        this._fetch({ useCache: true });
    }

    _notificationForTab(tabId) {
        return (this.props.notifications && this.props.notifications[tabId]) || {};
    }

    // Chips SmartFilterBar — même structure que les autres sous-dashboards
    // ({ id, label, icon }). Le compteur de chaque onglet est porté par son
    // SectionHeader (count=...) ; la pastille unread vient des notifications.
    get filterChips() {
        return [
            { id: "reception_fournisseurs", label: "Réception fournisseurs", icon: "fa-download" },
            { id: "transferts_entrants", label: "Transferts entrants", icon: "fa-sign-in" },
            { id: "transferts_sortants", label: "Transferts sortants", icon: "fa-sign-out" },
            { id: "mon_stock", label: "Mon stock", icon: "fa-th-large" },
            { id: "achats",    label: "Achats",    icon: "fa-shopping-cart" },
        ].map((chip) => {
            const notif = this._notificationForTab(chip.id);
            return { ...chip, unread: notif.unread, unreadCount: notif.item_count || notif.count };
        });
    }

    // --- Fetch --------------------------------------------------------------
    async _fetch({ useCache = false } = {}) {
        const tab = this.state.activeTab;
        // L'onglet Achats n'a pas de payload backend (vue native encastrée) :
        // on garde les KPIs (compteurs de chips) du dernier fetch.
        if (useCache && this._tabCache[tab]) {
            this.state.data = this._tabCache[tab];
            this.state.error = null;
            this.state.loading = false;
            return;
        }
        const seq = ++this._fetchSeq;
        this.state.loading = true;
        this.state.error = null;
        try {
            const data = await this.orm.call(
                "engine.dashboard", "get_sub_dashboard_payload",
                ["magasin", { tab }],
            );
            if (seq !== this._fetchSeq) return;
            this.state.data = data;
            this._tabCache[tab] = data;
        } catch (e) {
            if (seq !== this._fetchSeq) return;
            this.state.error = "Données indisponibles";
            this.state.data = null;
        } finally {
            if (seq === this._fetchSeq) this.state.loading = false;
        }
    }

    // --- Getters payload ----------------------------------------------------
    get kpis() { return (this.state.data && this.state.data.kpis) || {}; }
    // v19.0.38.282.0 — réceptions de pièces achetées (rapatriées de Logistique).
    get receptionFournisseurs() { return (this.state.data && this.state.data.reception_fournisseurs) || []; }
    // v19.0.38.202.0 — « Mon stock » = vue native stock.quant encastrée (cf
    // Achats). Le backend renvoie la config (emplacement Magasin + ids des vues).
    get monStockEmbed() { return (this.state.data && this.state.data.mon_stock_embed) || null; }

    get monStockViewProps() {
        const cfg = this.monStockEmbed;
        if (!cfg || !cfg.domain) return null;
        if (!this._monStockViewProps) {
            this._monStockViewProps = {
                type: "list",
                resModel: "stock.quant",
                // Liste SIMPLE read-only + vue de recherche native (filtres +
                // regroupements Détenteur / Emplacement / Produit / Lot).
                views: [[cfg.list_view_id, "list"], [cfg.search_view_id, "search"]],
                // v19.0.38.207.0 — tout le stock interne CHKEN (domaine fourni par
                // le backend : usage internal + société, hors rebut/transit/view).
                domain: cfg.domain,
                // Regroupé par DÉTENTEUR par défaut : stock entreprise vs pièces
                // d'un client en cycle dans des groupes distincts (sections
                // repliables, lisible même avec des centaines de pièces).
                context: { search_default_owner: 1 },
                // Pas d'échantillon flou quand il n'y a aucun quant (cf Achats).
                useSampleModel: false,
                // Lecture seule : clic ligne = fiche quant en pop-up, pas de création.
                selectRecord: (resId) => this.action.doAction({
                    type: "ir.actions.act_window",
                    res_model: "stock.quant",
                    res_id: resId,
                    views: [[false, "form"]],
                    target: "new",
                }),
                createRecord: () => {},
            };
        }
        return this._monStockViewProps;
    }
    // v19.0.38.226.0 (Augustin) — transferts séparés entrant / sortant.
    get transfertsEntrants() { return (this.state.data && this.state.data.transferts_entrants) || []; }
    get transfertsSortants() { return (this.state.data && this.state.data.transferts_sortants) || []; }
    // v19.0.38.252.0 — getter achatsWorklist RETIRÉ (cartes OWL Achats droppées,
    // le dashboard natif purchase encastré fait tout).
    // v19.0.38.273.3 — getter shelfOptions + handlers putaway custom RETIRÉS :
    // le rangement étagère passe par le transfert standard (Transferts entrants)
    // avec putaway natif (règles admin).

    // --- Transferts à valider : LE MAGASIN OUVRE ET VALIDE -----------------
    // v19.0.38.224.0 (Augustin — flux natif) — plus de validation 1-clic ni de
    // bouton « Fournir la zone » : le besoin crée déjà le transfert (chokepoint
    // backend), le magasinier OUVRE le picking natif, saisit/scanne les quantités
    // réellement prises et valide dedans. Un seul aller-retour.
    // v19.0.38.227.0 (Augustin) — le magasinier crée son PROPRE transfert (entrant
    // ou sortant) quand il en a besoin. Le backend crée un picking interne avec le
    // bout magasin figé et l'ouvre en formulaire (il complète + valide).
    async newTransfer(direction) {
        try {
            const action = await this.orm.call(
                "engine.dashboard", "magasin_new_transfer", [direction],
            );
            await this.action.doAction(action);
        } catch (e) {
            this.notification.add(
                `Création impossible : ${e.data?.message || e.message || e}`,
                { type: "danger" },
            );
        }
    }

    // Ouvre le transfert (picking) en mode NORMAL (formulaire) : saisie manuelle
    // des quantités, puis validation.
    async openPicking(pickingId) {
        await this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "stock.picking",
            res_id: pickingId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    // v19.0.38.232.0 (Augustin — scan opérationnel hybride) — Ouvre le transfert en
    // mode SCAN natif (stock_barcode réactivé) : on scanne les pièces sur le
    // transfert lui-même (lot = l'unité / produit = quantité) puis on valide. Le
    // CHOIX est laissé à l'utilisateur (bouton « Scanner » vs « Ouvrir »). Repli sur
    // le formulaire normal si stock_barcode est indispo / erreur (jamais bloquant).
    async openPickingScan(pickingId) {
        try {
            const action = await this.orm.call(
                "stock.picking", "action_open_picking_client_action", [[pickingId]],
            );
            if (action) {
                await this.action.doAction(action);
                return;
            }
        } catch (e) {
            this.notification.add(
                "Mode scan indisponible — ouverture en mode normal.",
                { type: "warning" },
            );
        }
        await this.openPicking(pickingId);
    }

    // --- Ouvertures rapides -------------------------------------------------
    async openMo(moId) {
        await this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "engine.refurbish.order",
            res_id: moId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    // --- Achats : VUE NATIVE encastrée comme widget -------------------------
    // v19.0.38.177.0 (Augustin) — on encastre la vue native « Demandes de prix »
    // (action purchase.purchase_rfq) TELLE QUELLE : control panel complet
    // (Nouveau / Uploader / recherche / sélecteur de vues), bannière KPI, liste.
    // Aucune retouche (couleurs, chrome). On reprend les paramètres exacts de
    // l'action (views, domaine [], contexte quotation_only) pour que le rendu
    // soit identique au plein écran.
    async _loadRfqAction() {
        try {
            this._rfqAction = await this.action.loadAction("purchase.purchase_rfq");
        } catch (e) {
            this._rfqAction = false;
        }
        this.state.rfqReady = true;
    }

    get rfqViewProps() {
        if (!this.state.rfqReady || !this._rfqAction) return null;
        if (!this._rfqViewProps) {
            this._rfqViewProps = {
                type: "list",
                resModel: "purchase.order",
                // Toutes les vues de l'action (list/kanban/form/pivot/graph/…)
                // → liste KPI par défaut + sélecteur de vues + vue de recherche.
                views: this._rfqAction.views,
                domain: [],
                context: { quotation_only: true },
                // v19.0.38.178.0 — la vue liste KPI native porte sample="1" :
                // quand il n'y a AUCUN bon de commande, Odoo affiche des données
                // d'exemple rendues FLOUES/délavées (overlay o_view_sample_data)
                // → effet « couleurs moches » dans le widget. On désactive
                // l'échantillon (prime sur l'arch, cf web/.../view.js:398) :
                // liste vide = état « aucun enregistrement » net. Les vrais bons
                // de commande s'affichent normalement, couleurs natives.
                useSampleModel: false,
                // Ouvre le formulaire natif au clic ligne / bouton Nouveau.
                createRecord: () => this._openPurchaseForm(false),
                selectRecord: (resId) => this._openPurchaseForm(resId),
            };
        }
        return this._rfqViewProps;
    }

    _openPurchaseForm(resId) {
        return this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "purchase.order",
            res_id: resId || false,
            views: [[false, "form"]],
            target: "current",
            context: { quotation_only: true },
        });
    }

    // --- Helpers d'affichage ------------------------------------------------
    fmtQty(q) {
        const n = Number(q || 0);
        return Number.isInteger(n) ? String(n) : n.toFixed(2);
    }
}

export { DashboardMagasin };
