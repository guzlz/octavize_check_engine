/** @odoo-module **/
// DashboardShell — composant racine multi-dashboards.
//
// Refonte 2026-05-02 : passage de 5 a 7 sous-dashboards (Commercial,
// Demontage, Magasin, Usinage, Assemblage, Logistique, Direction) alignes
// sur les secteurs reels de l'atelier (decision Augustin dashboard.md
// §critique 2026-04-28).
//
// Migration : l'ancien storage key contenait "atelier" / "reception" qui
// n'existent plus. _loadActive bascule automatiquement vers DEFAULT_SUB
// si la valeur stockee n'est plus valide.

import { registry } from "@web/core/registry";
import { useBus, useService } from "@web/core/utils/hooks";
import { user } from "@web/core/user";
import { Component, onWillStart, useState } from "@odoo/owl";
import { WithSearch } from "@web/search/with_search/with_search";
import { SearchBar } from "@web/search/search_bar/search_bar";

import { DashboardPrimarySidebar, PRIMARY_ITEMS } from "./dashboard_primary_sidebar";

// v3.11.6 (2026-05-08) : clic "Planning" dans la sidebar = ouverture directe
// du Gantt natif "Par ressource" (retour client : pas de page intermédiaire).
// v3.11.52 (2026-05-09) : bascule sur notre action custom action_planning_atelier_gantt
// qui groupe par engine_workcenter_kind + resource_id (ordre workflow + tous
// employés visibles via group_expand).
const PLANNING_DIRECT_ACTION = "octavize_check_engine.action_planning_atelier_gantt";
import { DashboardCommercial } from "./sub_commercial";
// v3.11.6 : sub_planning n'est plus monté (clic Planning sidebar = doAction direct).
import { DashboardDemontage } from "./sub_demontage";
import { DashboardMagasin } from "./sub_magasin";
import { DashboardUsinage } from "./sub_usinage";
import { DashboardAssemblage } from "./sub_assemblage";
import { DashboardLogistique } from "./sub_logistique";
import { DashboardDirection } from "./sub_direction";
import { DashboardDirectionProduction } from "./sub_direction_production";
// v19.0.30.0.19 Sprint Costing E2E Phase 4 : sub-dashboard Rentabilité.
import { DashboardRentabilite } from "./sub_rentabilite";

const STORAGE_KEY = "octavize_check_engine.activeSubDashboard";
const DEFAULT_SUB = "commercial";
// v3.11.2 : "planning" ajouté en sub-dashboard à part entière (retours client).
const VALID_SUBS = [
    "commercial",
    "planning",
    "demontage",
    "magasin",
    "usinage",
    "assemblage",
    "logistique",
    "direction_production",
    "rentabilite",
    "direction",
];

// v19.0.38.178 (Augustin) — visibilité des ESPACES dashboard par RÔLE, alignée
// sur le masquage navbar (même source de vérité = les groupes de rôle). Chaque
// espace → liste de groupes qui le voient ; l'admin (group_role_admin) voit TOUT.
// Filtre côté CLIENT (ergonomie « chacun son espace ») ; la protection des
// DONNÉES reste portée par les ACL (que les rôles embarquent). Les espaces de
// pilotage (R-Prod / KPI / Planning) = admin uniquement (liste vide).
const ROLE_PREFIX = "octavize_check_engine.";
const SUB_DASHBOARD_GROUPS = {
    commercial: ["group_role_commercial", "group_addon_commercial"],
    demontage: ["group_role_atelier_valo", "group_addon_atelier_valo"],
    magasin: ["group_role_magasin", "group_addon_magasin"],
    usinage: ["group_role_atelier_rectif", "group_addon_atelier_rectif"],
    assemblage: ["group_role_atelier_fab", "group_addon_atelier_fab"],
    logistique: ["group_role_magasin", "group_addon_magasin"],
    direction_production: [],
    direction: [],
    planning: [],
};

class DashboardShell extends Component {
    static template = "octavize_check_engine.DashboardShell";
    static components = {
        WithSearch,
        SearchBar,
        DashboardPrimarySidebar,
        DashboardCommercial,
        DashboardDemontage,
        DashboardMagasin,
        DashboardUsinage,
        DashboardAssemblage,
        DashboardLogistique,
        DashboardDirectionProduction,
        DashboardRentabilite,
        DashboardDirection,
    };
    static props = { "*": true };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.viewService = useService("view");
        // v19.0.38.204.0 (Scan) — écoute douchette CONTINUE au niveau shell (donc
        // sur TOUS les espaces) via le service natif `barcode` (module barcodes) :
        // il bufferise les frappes, détecte le burst douchette (Enter de fin) et
        // IGNORE la saisie dans un champ (R3 : zéro keydown maison). Le code scanné
        // est routé vers resolve_barcode → navigation. useBus se désabonne au
        // démontage du composant (pas de fuite de listener).
        this.barcode = useService("barcode");
        useBus(this.barcode.bus, "barcode_scanned", this.onBarcodeScanned.bind(this));
        // v19.0.36.54.0 — SearchBar native GLOBALE au niveau shell : WithSearch
        // charge la search view dossier et fournit env.searchModel à tout le
        // dashboard. La barre est fixe tout en haut ; le domaine filtre l'onglet
        // actif (consommé par le sous-dashboard Commercial).
        this.withSearchProps = null;
        this.state = useState({
            activeSubDashboard: this._loadActive(),
            notifications: { primary: {}, children: {} },
            // null = pas encore résolu (onWillStart le calcule avant le 1er rendu).
            allowedSubs: null,
            // v19.0.39.x — couleurs des flux (charte engine.report.color), posées
            // en variables CSS --grev-* sur la racine grev-dash-shell → héritées
            // par TOUS les sous-dashboards (bordures gauche de flux des cartes).
            flowColors: {},
        });
        this.selectSubDashboard = this.selectSubDashboard.bind(this);
        this.markNotificationRead = this.markNotificationRead.bind(this);

        onWillStart(async () => {
            const viewResult = await this.viewService.loadViews({
                resModel: "engine.dossier",
                context: {
                    search_view_ref:
                        "octavize_check_engine.engine_dossier_view_search_dashboard",
                },
                views: [[false, "search"]],
            });
            this.withSearchProps = {
                resModel: "engine.dossier",
                searchViewArch: viewResult.views.search.arch,
                searchViewId: viewResult.views.search.id,
                searchViewFields: viewResult.fields,
                searchMenuTypes: ["filter", "favorite"],
                loadIrFilters: true,
            };
            await this._fetchNotifications();
            await this._fetchFlowColors();
            await this._markActiveChildRead();
            // v19.0.38.178 — filtre des espaces dashboard par rôle (cf navbar).
            this.state.allowedSubs = await this._computeAllowedSubs();
            if (
                this.state.allowedSubs.length &&
                !this.state.allowedSubs.includes(this.state.activeSubDashboard)
            ) {
                // L'espace mémorisé n'est plus visible pour ce rôle → 1er permis.
                this.selectSubDashboard(this.state.allowedSubs[0]);
            }
        });
    }

    // Retourne les ids d'espaces visibles pour l'utilisateur courant. Admin =
    // tout. Sinon : un espace est visible si l'utilisateur a un des groupes
    // listés dans SUB_DASHBOARD_GROUPS. Checks groupés (Promise.all, hasGroup
    // est caché côté client).
    async _computeAllowedSubs() {
        const wanted = new Set(["group_role_admin"]);
        for (const gs of Object.values(SUB_DASHBOARD_GROUPS)) {
            gs.forEach((g) => wanted.add(g));
        }
        const checks = await Promise.all(
            [...wanted].map((g) =>
                user.hasGroup(ROLE_PREFIX + g).then((ok) => [g, ok])
            )
        );
        const has = new Set(checks.filter(([, ok]) => ok).map(([g]) => g));
        const allIds = PRIMARY_ITEMS.map((i) => i.id);
        if (has.has("group_role_admin")) {
            return allIds;
        }
        return allIds.filter((id) =>
            (SUB_DASHBOARD_GROUPS[id] || []).some((g) => has.has(g))
        );
    }

    _loadActive() {
        try {
            const raw = window.localStorage.getItem(STORAGE_KEY);
            if (raw && VALID_SUBS.includes(raw)) return raw;
        } catch (e) { /* ignore */ }
        return DEFAULT_SUB;
    }

    _persistActive(id) {
        try { window.localStorage.setItem(STORAGE_KEY, id); } catch (e) { /* ignore */ }
    }

    selectSubDashboard(id) {
        if (!VALID_SUBS.includes(id)) return;
        // v3.11.6 : "Planning" → ouvre directement le Gantt natif par ressource
        // (pas de page intermédiaire). Comportement décidé 2026-05-08.
        if (id === "planning") {
            this.action.doAction(PLANNING_DIRECT_ACTION);
            return;
        }
        if (id === this.state.activeSubDashboard) return;
        this.state.activeSubDashboard = id;
        this._persistActive(id);
        this._markActiveChildRead();
    }

    _activeChildScope(primary = this.state.activeSubDashboard) {
        // v19.0.38.252.0 (Augustin — réalignement notifications) : clés
        // localStorage = celles RÉELLEMENT écrites par chaque composant
        // (magasin écrivait ".magasin.tab", le shell lisait ".magasin.activeTab"
        // → mark-read sur "magasin.overview", onglet mort depuis v33 → badge
        // jamais vidé). Défauts = DEFAULT_TAB/FILTER réels des composants.
        const storageMap = {
            commercial: "octavize_check_engine.dashboard.activeTab",
            demontage: "octavize_check_engine.demontage.filter",
            magasin: "octavize_check_engine.magasin.tab",
            usinage: "octavize_check_engine.usinage.view",
            assemblage: "octavize_check_engine.assemblage.filter",
            logistique: "octavize_check_engine.logistique.filter",
            direction_production: "octavize_check_engine.direction_production.activeTab",
        };
        const defaultMap = {
            commercial: "matching",
            demontage: "planifie",
            magasin: "transferts_entrants",
            usinage: "planifie",
            assemblage: "planifie",
            logistique: "a_recevoir",
            direction_production: "a_planifier",
        };
        if (!storageMap[primary]) return primary;
        let child = defaultMap[primary];
        try {
            child = window.localStorage.getItem(storageMap[primary]) || child;
        } catch (e) { /* ignore */ }
        return `${primary}.${child}`;
    }

    childNotifications(primary) {
        const children = this.state.notifications.children || {};
        return children[primary] || {};
    }

    async _fetchNotifications() {
        try {
            this._applyNotifications(await this.orm.call(
                "engine.dashboard",
                "get_dashboard_notifications",
                [],
            ));
        } catch (e) {
            this.state.notifications = { primary: {}, children: {} };
        }
    }

    // v19.0.39.x — charge les couleurs des flux une seule fois (charte
    // engine.report.color, éditable client) et les expose en state pour le
    // getter flowColorStyle (variables CSS sur la racine du shell).
    async _fetchFlowColors() {
        try {
            const colors = await this.orm.call(
                "engine.dashboard", "get_flow_colors", [],
            );
            if (colors && typeof colors === "object") {
                this.state.flowColors = colors;
            }
        } catch (e) {
            this.state.flowColors = {};
        }
    }

    // v19.0.39.x — variables CSS des couleurs de FLUX, posées sur la racine
    // commune grev-dash-shell → héritées par TOUS les sous-dashboards. Les
    // cartes d'OF / d'opération portent une classe flow-{matching|es|usinage|
    // garantie|magasin_batch} dont la bordure gauche lit ces vars (avec fallback
    // hex en SCSS). Recolorer un flux dans Réglages se répercute ici partout.
    get flowColorStyle() {
        const fc = this.state.flowColors || {};
        const parts = [];
        if (fc.matching)      parts.push(`--grev-matching: ${fc.matching}`);
        if (fc.es)            parts.push(`--grev-es: ${fc.es}`);
        if (fc.usinage)       parts.push(`--grev-usinage: ${fc.usinage}`);
        if (fc.garantie)      parts.push(`--grev-garantie: ${fc.garantie}`);
        if (fc.magasin_batch) parts.push(`--grev-magasin_batch: ${fc.magasin_batch}`);
        return parts.join("; ");
    }

    // v19.0.38.41.0 (piste 1) — ne réassigner state.notifications (donc ne
    // re-render tout le dashboard) que si le contenu a RÉELLEMENT changé.
    // Avant : chaque mark_read réassignait un nouvel objet identique → re-render
    // global systématique, amplifié par les <View> natives encastrées. Garde
    // systémique (protège tous les sous-dashboards), comparaison structurelle.
    _applyNotifications(next) {
        if (!next) return;
        try {
            if (JSON.stringify(next) === JSON.stringify(this.state.notifications)) {
                return;
            }
        } catch (e) { /* en cas de cycle JSON improbable, on réassigne */ }
        this.state.notifications = next;
    }

    async _markActiveChildRead() {
        const scope = this._activeChildScope();
        if (!scope.includes(".")) return;
        await this.markNotificationRead(scope);
    }

    async markNotificationRead(scope) {
        if (!scope) return;
        try {
            // v19.0.38.41.0 (piste 1) : via _applyNotifications → pas de
            // réassignation (donc pas de re-render) si rien n'a changé.
            this._applyNotifications(await this.orm.call(
                "engine.dashboard",
                "mark_dashboard_notifications_read",
                [[scope]],
            ));
        } catch (e) { /* ignore */ }
    }

    // v19.0.38.204.0 (Scan) — la douchette émet sur le bus du service `barcode` ;
    // on résout le code (VIN moteur / réf OF / lot pièce / code produit magasin)
    // côté serveur et on navigue vers la fiche cible. Aucun buffer/timing ici :
    // tout est porté par le service natif.
    onBarcodeScanned(ev) {
        const code = ev && ev.detail && ev.detail.barcode;
        if (code) {
            this._resolveAndNavigate(code);
        }
    }

    async _resolveAndNavigate(barcode) {
        const bc = (barcode || "").trim();
        if (!bc) {
            return;
        }
        try {
            const result = await this.orm.call(
                "engine.dashboard", "resolve_barcode", [bc],
            );
            if (result && result.error) {
                this.notification.add(result.error, { type: "warning" });
                return;
            }
            if (result && result.action) {
                if (result.label) {
                    this.notification.add(result.label, { type: "success" });
                }
                this.action.doAction(result.action);
            }
        } catch (e) {
            this.notification.add(
                "Erreur lors de la résolution du code-barres",
                { type: "danger" },
            );
        }
    }

    // v3.11.2 (2026-05-08) : label de la section active pour le banner contextuel.
    get activeSubLabel() {
        const item = PRIMARY_ITEMS.find(i => i.id === this.state.activeSubDashboard);
        return item ? item.label : "";
    }
}

registry.category("actions").add("octavize_check_engine.dashboard_atelier", DashboardShell);

export { DashboardShell };
