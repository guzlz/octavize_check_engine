/** @odoo-module **/
// Sous-dashboard Commercial — anciennement DashboardAtelierApp.
// Reprend integralement la vue dossiers moteur (KPIs Delai client, cartes par
// type_OF, sidebar pays/moteurs ratio stock). Designe par registry tag
// "octavize_check_engine.dashboard_commercial" et template
// "octavize_check_engine.DashboardCommercial".

import { useService } from "@web/core/utils/hooks";
import {
    Component,
    onMounted,
    onWillStart,
    onWillUnmount,
    onWillUpdateProps,
    useState,
} from "@odoo/owl";

import { DashboardHeader } from "./dashboard_header";
import { DashboardTabs } from "./dashboard_tabs";
import { DashboardKpis } from "./dashboard_kpis";
import { DashboardAlerts } from "./dashboard_alerts";
import { DashboardSidebar } from "./dashboard_sidebar";
import { DashboardDossierCard } from "./dashboard_dossier_card";
import { DashboardConstructibility } from "./dashboard_constructibility";
import { DashboardScanPopup } from "./dashboard_scan_popup";
import { useDashboardRefresh } from "./use_dashboard_refresh";
import { SmartFilterBar } from "./smart_filter_bar";

const STORAGE_KEY = "octavize_check_engine.dashboard.activeTab";
const FILTERS_KEY = "octavize_check_engine.dashboard.filters";
const DEFAULT_TAB = "matching";
const SEARCH_DEBOUNCE_MS = 300;
const PREFS_DEBOUNCE_MS = 600;
const DEFAULT_DATE_RANGE = { preset: "all", date_from: "", date_to: "" };

// v3.11.2 (2026-05-08) : drop tab "Général" + reorder Matching/ES/Garantie/Usinage
// (retours client). "Usinage" garde son label final (au lieu de "Rectification").
export const TABS = [
    { id: "matching", label: "Matching", variant: "matching" },
    { id: "es",       label: "ES",       variant: "es" },
    { id: "garantie", label: "Garantie", variant: "garantie" },
    { id: "usinage",  label: "Usinage",  variant: "usinage" },
];

// v19.0.36.48.0 (Augustin 2026-05-30) — vue kanban en colonnes.
// Mirroir JS de STATE_TO_BUCKET (engine_dashboard.py) : regroupe les statuts
// dossier en 5 macro-phases = 5 colonnes kanban. Les états précoces non
// mappés (devis, acompte, réception...) tombent dans "valorisation".
const VIEWMODE_KEY = "octavize_check_engine.dashboard.viewMode";
const SIDEBAR_KEY = "octavize_check_engine.dashboard.sidebarOpen";

const STATE_TO_BUCKET = {
    accueil: "valorisation", devis: "valorisation", devis_confirme: "valorisation",
    acompte: "valorisation", acompte_paye: "valorisation", prise_en_charge: "valorisation",
    reception_faite: "valorisation", demontage_planifie: "valorisation",
    demontage: "valorisation", cq_demontage: "valorisation",
    attente_client: "valorisation",
    sablage: "magasin", cq_valorisation: "magasin", magasin: "magasin",
    rectification: "rectification",
    assemblage: "fabrication", cq_final: "fabrication",
    pret_livrer: "sortie", livre: "sortie", archive: "sortie", refuse: "sortie",
};

// Ordre + identité visuelle des colonnes (progression atelier gauche→droite).
// v19.0.38.58.0 (Augustin) — palette PHASE volontairement DISTINCTE des couleurs
// de FLUX (matching=orange, ES=gris, usinage=vert, garantie=bleu) pour ne pas les
// confondre : indigo / violet / rose / teal / or. (couleur conservée pour la
// lisibilité des en-têtes même si les colonnes sont désormais 1-par-statut.)
export const KANBAN_BUCKETS = [
    { key: "valorisation",  label: "Valorisation",  color: "#6366f1" },
    { key: "magasin",       label: "Magasin",       color: "#a855f7" },
    { key: "rectification", label: "Rectification", color: "#ec4899" },
    { key: "fabrication",   label: "Fabrication",   color: "#14b8a6" },
    { key: "sortie",        label: "Sortie",        color: "#eab308" },
];

class DashboardCommercial extends Component {
    static template = "octavize_check_engine.DashboardCommercial";
    static components = {
        DashboardHeader,
        DashboardTabs,
        DashboardKpis,
        DashboardAlerts,
        DashboardSidebar,
        DashboardDossierCard,
        DashboardConstructibility,
        DashboardScanPopup,
        SmartFilterBar,
    };
    static props = {
        notifications: { type: Object, optional: true },
        onMarkRead: { type: Function, optional: true },
        // v19.0.36.53.0 — domaine fourni par la SearchBar native (via WithSearch).
        searchDomain: { type: Array, optional: true },
        "*": true,
    };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");

        this.tabs = TABS;

        this.state = useState({
            activeTab: this._loadActiveTab(),
            viewMode: this._loadViewMode(),  // 'grid' | 'kanban'
            sidebarOpen: this._loadSidebarOpen(),  // colonne filtres dépliée ?
            filters: this._loadFilters(),
            selectedAdvisor: null,
            data: null,
            loading: true,
            error: null,
            lastRefresh: null,
            cards: [],
            sidebar: null,
            constructibility: null,
            searchQuery: "",
            searchOpen: false,
            searchResults: [],
            scanOpen: false,
            refreshTrigger: 0,
            settings: {
                polling_interval_ms: 600000,
            },
        });

        this.onTabChange = this.onTabChange.bind(this);
        this.setViewMode = this.setViewMode.bind(this);
        this.toggleSidebar = this.toggleSidebar.bind(this);
        this.onSearchInput = this.onSearchInput.bind(this);
        this.onSearchResult = this.onSearchResult.bind(this);
        this.onScanOpen = this.onScanOpen.bind(this);
        this.onScanClose = this.onScanClose.bind(this);
        this.onScanSubmit = this.onScanSubmit.bind(this);
        this.onNewDossier = this.onNewDossier.bind(this);
        this.onSidebarFilter = this.onSidebarFilter.bind(this);
        this.onConstructibilityAction = this.onConstructibilityAction.bind(this);
        this.onAdvisorChange = this.onAdvisorChange.bind(this);
        this.onCardClick = this.onCardClick.bind(this);
        this.onCardReports = this.onCardReports.bind(this);
        this.onAlertClick = this.onAlertClick.bind(this);
        this.manualRefresh = this.manualRefresh.bind(this);
        this.onKeyDown = this._onKeyDown.bind(this);
        this._searchTimer = null;
        this._prefsTimer = null;
        this._pollTimer = null;
        this._fetchSeq = 0;
        // v19.0.36.53.0 — domaine courant de la SearchBar native Odoo. Mis à
        // jour par onWillUpdateProps (le wrapper WithSearch pousse search.domain).
        this._searchDomain = this.props.searchDomain || [];

        onWillStart(async () => {
            await this._loadPreferences();
            await this._fetchPayload();
            this._markCurrentTabRead();
        });

        // À chaque facette posée/retirée dans la SearchBar, WithSearch re-render
        // et pousse un nouveau searchDomain → on recharge tout le tab (KPIs +
        // cartes) d'un coup.
        onWillUpdateProps((nextProps) => {
            const next = nextProps.searchDomain || [];
            if (JSON.stringify(next) !== JSON.stringify(this._searchDomain)) {
                this._searchDomain = next;
                this._fetchPayload(true);
            }
        });

        onMounted(() => {
            this._startPolling();
            window.addEventListener("keydown", this.onKeyDown);
        });

        onWillUnmount(() => {
            this._stopPolling();
            window.removeEventListener("keydown", this.onKeyDown);
            if (this._searchTimer) clearTimeout(this._searchTimer);
            if (this._prefsTimer) clearTimeout(this._prefsTimer);
        });

        // Augustin 2026-05-03 (S2bis) : ecoute le refresh global declenche
        // depuis la sidebar primaire (bouton bas-gauche).
        useDashboardRefresh(() => this.manualRefresh());
    }

    // -----------------------------------------------------------------
    // State & persistence helpers
    // -----------------------------------------------------------------
    _loadActiveTab() {
        try {
            const raw = window.localStorage.getItem(STORAGE_KEY);
            if (raw && TABS.some(t => t.id === raw)) return raw;
        } catch (e) { /* ignore */ }
        return DEFAULT_TAB;
    }

    _persistActiveTab(tab) {
        try { window.localStorage.setItem(STORAGE_KEY, tab); } catch (e) { /* ignore */ }
    }

    // ----------------------------------------------------------------
    // Vue Grille ⇄ Kanban (Augustin 2026-05-30)
    // ----------------------------------------------------------------
    _loadViewMode() {
        try {
            const raw = window.localStorage.getItem(VIEWMODE_KEY);
            if (raw === "grid" || raw === "kanban") return raw;
        } catch (e) { /* ignore */ }
        return "grid";
    }

    setViewMode(mode) {
        if (mode !== "grid" && mode !== "kanban") return;
        if (this.state.viewMode === mode) return;
        this.state.viewMode = mode;
        try { window.localStorage.setItem(VIEWMODE_KEY, mode); } catch (e) { /* ignore */ }
    }

    // Colonne filtres dépliable/repliable. Défaut : ouverte sur grand écran,
    // repliée sur tablette/mobile (pour laisser 4 cartes de large).
    _loadSidebarOpen() {
        try {
            const raw = window.localStorage.getItem(SIDEBAR_KEY);
            if (raw === "open") return true;
            if (raw === "collapsed") return false;
        } catch (e) { /* ignore */ }
        try { return window.innerWidth > 1100; } catch (e) { return true; }
    }

    toggleSidebar() {
        this.state.sidebarOpen = !this.state.sidebarOpen;
        try {
            window.localStorage.setItem(
                SIDEBAR_KEY, this.state.sidebarOpen ? "open" : "collapsed",
            );
        } catch (e) { /* ignore */ }
    }

    // v19.0.38.56.0 (Augustin) — UNE colonne par STATUT dossier réel (pas
    // d'agrégation par macro-phase) : reflète exactement la sélection
    // engine.dossier.state, dans l'ordre de la statusbar. La couleur d'en-tête
    // reprend celle de la macro-phase (STATE_TO_BUCKET) juste pour la lisibilité.
    // L'ordre des cartes (récence desc côté serveur) est préservé par colonne.
    get cardColumns() {
        const states = (this.state.data && this.state.data.dossier_states) || [];
        const bucketColor = {};
        for (const b of KANBAN_BUCKETS) bucketColor[b.key] = b.color;
        const columns = states.map((s) => ({
            key: s.key,
            label: s.label,
            color: bucketColor[STATE_TO_BUCKET[s.key]] || "#64748b",
            cards: [],
        }));
        const byKey = {};
        for (const c of columns) byKey[c.key] = c;
        for (const card of this.state.cards || []) {
            if (byKey[card.state]) byKey[card.state].cards.push(card);
        }
        return columns;
    }

    // v19.0.38.58.0 — variables CSS des couleurs de FLUX, alimentées par la charte
    // engine.report.color (payload.flow_colors). Injectées sur la racine du
    // dashboard → bordures/pastilles de carte (.type-* { var(--grev-*) }) suivent
    // la charte. Le client recolore les flux depuis Réglages, ça se répercute ici.
    get flowColorStyle() {
        const fc = (this.state.data && this.state.data.flow_colors) || {};
        const parts = [];
        if (fc.matching) parts.push(`--grev-matching: ${fc.matching}`);
        if (fc.es) parts.push(`--grev-es: ${fc.es}`);
        if (fc.usinage) parts.push(`--grev-usinage: ${fc.usinage}`);
        if (fc.garantie) parts.push(`--grev-garantie: ${fc.garantie}`);
        // v19.0.39.x — 5e flux (fabrication magasin). Le shell pose déjà ces
        // vars sur la racine commune ; on les redéclare ici par cohérence (la
        // racine grev-dash-app du commerce peut être lue isolément).
        if (fc.magasin_batch) parts.push(`--grev-magasin_batch: ${fc.magasin_batch}`);
        return parts.join("; ");
    }

    _loadFilters() {
        try {
            const raw = window.localStorage.getItem(FILTERS_KEY);
            if (raw) {
                const parsed = JSON.parse(raw);
                if (parsed && typeof parsed === "object") return parsed;
            }
        } catch (e) { /* ignore */ }
        return {
            // v3.11.9 : Matching et ES exposent simultanément Modèle moteur + Pays.
            // v3.11.12 : Usinage et Garantie idem (retour client 2026-05-09).
            matching: { motor_template_id: null, country_ids: [], date_range: { ...DEFAULT_DATE_RANGE } },
            es:       { motor_template_id: null, country_ids: [], date_range: { ...DEFAULT_DATE_RANGE } },
            usinage:  { motor_template_id: null, country_ids: [], date_range: { ...DEFAULT_DATE_RANGE } },
            garantie: { motor_template_id: null, country_ids: [], coverage: "", date_range: { ...DEFAULT_DATE_RANGE } },
        };
    }

    // -----------------------------------------------------------------
    // Date range filter (Augustin 2026-05-02 — refonte dashboard)
    // -----------------------------------------------------------------
    onDateRangeChange(range) {
        const tab = this.state.activeTab;
        if (!this.state.filters[tab]) this.state.filters[tab] = {};
        this.state.filters[tab].date_range = range || { ...DEFAULT_DATE_RANGE };
        this._persistFilters();
        this._schedulePrefsSync();
        this._fetchPayload();
    }

    get currentDateRange() {
        const tab = this.state.activeTab;
        const f = this.state.filters[tab] || {};
        return f.date_range || { ...DEFAULT_DATE_RANGE };
    }

    // -----------------------------------------------------------------
    // Marquage lu element-level (Augustin 2026-05-31)
    // Une pastille de carte ne disparaît QUE lorsqu'on clique sur la carte
    // (ouverture du dossier). Plus d'auto-mark au bout d'un timer.
    // -----------------------------------------------------------------
    async _markDossierRead(dossierId) {
        if (!dossierId) return;
        try {
            await this.orm.call(
                "engine.dashboard", "mark_elements_read",
                [[{ model: "engine.dossier", id: dossierId }]],
            );
        } catch (e) { /* ignore */ }
        // Reflète localement (la pastille part immédiatement sans refetch)
        for (const c of (this.state.cards || [])) {
            if (c && c.id === dossierId) c.unread = false;
        }
    }

    _persistFilters() {
        try { window.localStorage.setItem(FILTERS_KEY, JSON.stringify(this.state.filters)); } catch (e) { /* ignore */ }
    }

    async _loadPreferences() {
        try {
            const prefs = await this.orm.call("engine.dashboard", "get_user_dashboard_preferences", []);
            if (prefs && typeof prefs === "object") {
                if (prefs.activeTab && TABS.some(t => t.id === prefs.activeTab)) {
                    this.state.activeTab = prefs.activeTab;
                }
                if (prefs.filters && typeof prefs.filters === "object") {
                    Object.assign(this.state.filters, prefs.filters);
                }
                if (prefs.selectedAdvisor !== undefined) {
                    this.state.selectedAdvisor = prefs.selectedAdvisor;
                }
            }
        } catch (e) {
            // Fallback localStorage
        }
    }

    _schedulePrefsSync() {
        if (this._prefsTimer) clearTimeout(this._prefsTimer);
        this._prefsTimer = setTimeout(() => {
            this.orm.call("engine.dashboard", "set_user_dashboard_preferences", [{
                activeTab: this.state.activeTab,
                filters: this.state.filters,
                selectedAdvisor: this.state.selectedAdvisor,
            }]).catch(() => {});
        }, PREFS_DEBOUNCE_MS);
    }

    // -----------------------------------------------------------------
    // Data fetching
    // -----------------------------------------------------------------
    _resolveAdvisorUserIds() {
        const v = this.state.selectedAdvisor;
        if (!v) return null;
        if (v === "me") {
            const uid = this.env.services.user && this.env.services.user.userId;
            return uid ? [uid] : null;
        }
        if (typeof v === "number") return [v];
        return null;
    }

    async _fetchPayload(silent = false) {
        const seq = ++this._fetchSeq;
        if (!silent) this.state.loading = true;
        this.state.error = null;
        const tab = this.state.activeTab;
        const baseFilters = this.state.filters[tab] || {};
        const advisorIds = this._resolveAdvisorUserIds();
        const filters = advisorIds ? { ...baseFilters, user_ids: advisorIds } : { ...baseFilters };
        // v19.0.36.53.0 — domaine de la SearchBar native : KPIs filtrés aussi.
        filters.search_domain = this._searchDomain || [];
        try {
            const data = await this.orm.call(
                "engine.dashboard",
                "get_dashboard_data",
                [tab, filters],
            );
            if (seq !== this._fetchSeq) return;
            this.state.data = data || {};
            if (data && data.settings && data.settings.polling_interval_ms) {
                const nextInterval = data.settings.polling_interval_ms;
                if (nextInterval !== this.state.settings.polling_interval_ms) {
                    this.state.settings.polling_interval_ms = nextInterval;
                    this._startPolling();
                }
            }

            await this._fetchTabData(tab, filters);
            if (seq !== this._fetchSeq) return;

            this.state.lastRefresh = new Date();
        } catch (e) {
            if (seq !== this._fetchSeq) return;
            this.state.error = (e && e.data && e.data.message) || (e && e.message) || "Erreur de chargement";
            console.error("[DashboardCommercial] fetch payload failed", e);
        } finally {
            if (seq === this._fetchSeq) {
                this.state.loading = false;
            }
        }
    }

    async _fetchTabData(tab, filters) {
        const userIds = this._resolveAdvisorUserIds();
        if (tab === "matching") {
            // v3.11.9 (2026-05-09) : sidebar Matching = modèles moteur + pays (retour client).
            const sidebar = await this.orm.call("engine.dashboard", "get_engine_motor_sidebar", ["matching"]);
            const cards = await this.orm.call("engine.dashboard", "get_matching_dossiers",
                [filters.motor_template_id || null, filters.country_ids || null, 60, userIds,
                 this._searchDomain || []]);
            this.state.sidebar = {
                mode: "motors_simple",
                items: (sidebar && sidebar.items) || [],
                total: (sidebar && sidebar.total) || 0,
                countries: (sidebar && sidebar.countries) || [],
            };
            this.state.cards = cards || [];
            this.state.constructibility = null;
            return;
        }
        if (tab === "es") {
            // v3.11.9 : sidebar ES = modèles ES (avec stock) + pays.
            const [motors, countrySb] = await Promise.all([
                this.orm.call("engine.dashboard", "get_es_constructibility_data", []),
                this.orm.call("engine.dashboard", "get_country_sidebar", ["es"]),
            ]);
            const cards = await this.orm.call("engine.dashboard", "get_es_dossiers",
                [filters.motor_template_id || null, filters.country_ids || null, 60, userIds,
                 this._searchDomain || []]);
            this.state.sidebar = {
                mode: "motors",
                items: motors || [],
                countries: (countrySb && countrySb.countries) || [],
            };
            this.state.cards = cards || [];
            this.state.constructibility = null;
            return;
        }
        if (tab === "usinage") {
            // v3.11.12 (2026-05-09) : sidebar Usinage = Pays + Modèles moteur (retour client).
            const sidebar = await this.orm.call("engine.dashboard", "get_engine_motor_sidebar", ["usinage"]);
            const cards = await this.orm.call("engine.dashboard", "get_usinage_dossiers",
                [filters.motor_template_id || null, filters.country_ids || null, 60, userIds,
                 this._searchDomain || []]);
            this.state.sidebar = {
                mode: "motors_simple",
                items: (sidebar && sidebar.items) || [],
                total: (sidebar && sidebar.total) || 0,
                countries: (sidebar && sidebar.countries) || [],
            };
            this.state.cards = cards || [];
            this.state.constructibility = null;
            return;
        }
        if (tab === "garantie") {
            // v3.11.12 : sidebar Garantie = Pays + Modèles moteur + Couverture (retour client).
            const sidebar = await this.orm.call("engine.dashboard", "get_engine_motor_sidebar", ["garantie"]);
            const cards = await this.orm.call("engine.dashboard", "get_garantie_dossiers",
                [filters.motor_template_id || null, filters.country_ids || null,
                 filters.coverage || null, 60, userIds, this._searchDomain || []]);
            this.state.sidebar = {
                mode: "motors_simple",
                items: (sidebar && sidebar.items) || [],
                total: (sidebar && sidebar.total) || 0,
                countries: (sidebar && sidebar.countries) || [],
                coverage: filters.coverage || "",  // utilisé par le t-if Couverture
                showCoverage: true,
            };
            this.state.cards = cards || [];
            this.state.constructibility = null;
            return;
        }
    }

    // -----------------------------------------------------------------
    // Polling
    // -----------------------------------------------------------------
    _startPolling() {
        this._stopPolling();
        const ms = this.state.settings.polling_interval_ms || 600000;
        this._pollTimer = setInterval(() => {
            if (this.state.loading) return;
            this._fetchPayload(true).catch(() => {});
        }, ms);
    }

    _stopPolling() {
        if (this._pollTimer) {
            clearInterval(this._pollTimer);
            this._pollTimer = null;
        }
    }

    async manualRefresh() {
        if (this.state.loading) return;
        await this._fetchPayload(false);
    }

    // -----------------------------------------------------------------
    // Tab navigation
    // -----------------------------------------------------------------
    async onTabChange(tabId) {
        if (tabId === this.state.activeTab) return;
        if (!TABS.some(t => t.id === tabId)) return;
        this.state.activeTab = tabId;
        this._persistActiveTab(tabId);
        this._schedulePrefsSync();
        await this._fetchPayload();
        this._markCurrentTabRead();
    }

    _markCurrentTabRead() {
        if (this.props.onMarkRead) {
            this.props.onMarkRead(`commercial.${this.state.activeTab}`);
        }
    }

    // -----------------------------------------------------------------
    // Sidebar filters
    // -----------------------------------------------------------------
    async onSidebarFilter(payload) {
        const tab = this.state.activeTab;
        if (!this.state.filters[tab]) this.state.filters[tab] = {};
        // v3.11.9/12 : payload.kind="country" → toggle country_ids (multi),
        // payload.kind="coverage" → toggle coverage (garantie),
        // sinon → toggle motor_template_id (single) pour tous les tabs.
        if (payload && payload.kind === "country") {
            const list = this.state.filters[tab].country_ids || [];
            const idx = list.indexOf(payload.id);
            if (idx >= 0) list.splice(idx, 1);
            else list.push(payload.id);
            this.state.filters[tab].country_ids = list;
        } else if (tab === "garantie" && payload.kind === "coverage") {
            this.state.filters.garantie.coverage =
                this.state.filters.garantie.coverage === payload.id ? "" : payload.id;
        } else {
            // Filtre modèle moteur (Matching/ES/Garantie/Usinage) — single-select toggle.
            this.state.filters[tab].motor_template_id =
                this.state.filters[tab].motor_template_id === payload.id ? null : payload.id;
        }
        this._persistFilters();
        this._schedulePrefsSync();
        await this._fetchPayload();
    }

    // -----------------------------------------------------------------
    // Search
    // -----------------------------------------------------------------
    onSearchInput(query) {
        this.state.searchQuery = query;
        if (this._searchTimer) clearTimeout(this._searchTimer);
        if (!query || query.trim().length < 2) {
            this.state.searchResults = [];
            this.state.searchOpen = false;
            return;
        }
        this._searchTimer = setTimeout(async () => {
            try {
                const results = await this.orm.call("engine.dashboard", "search_global", [query, 8]);
                this.state.searchResults = results || [];
                this.state.searchOpen = true;
            } catch (e) {
                this.state.searchResults = [];
            }
        }, SEARCH_DEBOUNCE_MS);
    }

    onSearchResult(item) {
        this.state.searchOpen = false;
        this.state.searchQuery = "";
        this.state.searchResults = [];
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: item.model,
            res_id: item.id,
            view_mode: "form",
            views: [[false, "form"]],
            target: "current",
        });
    }

    // -----------------------------------------------------------------
    // Scan popup
    // -----------------------------------------------------------------
    onScanOpen()  { this.state.scanOpen = true; }
    onScanClose() { this.state.scanOpen = false; }

    async onScanSubmit(barcode) {
        if (!barcode) return;
        try {
            const result = await this.orm.call("engine.dashboard", "resolve_barcode", [barcode]);
            if (result && result.error) {
                this.notification.add(result.error, { type: "warning" });
                return;
            }
            if (result && result.action) {
                this.state.scanOpen = false;
                if (result.label) {
                    this.notification.add(result.label, { type: "success" });
                }
                this.action.doAction(result.action);
            }
        } catch (e) {
            this.notification.add("Erreur lors de la résolution du code-barres", { type: "danger" });
        }
    }

    // -----------------------------------------------------------------
    // New dossier dropdown
    // -----------------------------------------------------------------
    onNewDossier(type) {
        const map = {
            matching: "octavize_check_engine.action_engine_dossier_new_matching",
            es:       "octavize_check_engine.action_engine_dossier_new_es",
            usinage:  "octavize_check_engine.action_engine_dossier_new_usinage",
            garantie: "octavize_check_engine.action_engine_warranty_open_wizard",
        };
        const xmlid = map[type];
        if (!xmlid) return;
        this.action.doAction(xmlid);
    }

    // -----------------------------------------------------------------
    // Cards
    // -----------------------------------------------------------------
    async onCardClick(dossier) {
        if (!dossier || !dossier.id) return;
        await this._markDossierRead(dossier.id);
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "engine.dossier",
            res_id: dossier.id,
            view_mode: "form",
            views: [[false, "form"]],
            target: "current",
        });
    }

    async onCardReports(dossier) {
        if (!dossier || !dossier.id) return;
        await this._markDossierRead(dossier.id);
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "engine.dossier",
            res_id: dossier.id,
            view_mode: "form",
            views: [[false, "form"]],
            target: "current",
            context: { default_active_tab: "rapports" },
        });
    }

    // -----------------------------------------------------------------
    // Alerts
    // -----------------------------------------------------------------
    onAlertClick(alert) {
        if (!alert || !alert.id) return;
        const map = {
            awaiting_go_7d: {
                res_model: "engine.dossier",
                domain: [["state", "=", "attente_client"]],
                name: "Diagnostic en attente GO",
            },
            pickings_late: {
                res_model: "stock.picking",
                domain: [["state", "in", ["assigned", "confirmed", "waiting"]]],
                name: "Pickings en retard",
            },
            rfq_to_validate: {
                res_model: "purchase.order",
                domain: [["state", "=", "draft"]],
                name: "RFQ brouillon en attente",
            },
            workorders_blocked_24h: {
                res_model: "engine.refurbish.operation",
                domain: [["state", "=", "blocked"]],
                name: "Workorders bloqués",
            },
        };
        const conf = map[alert.id];
        if (!conf) return;
        this.action.doAction({
            type: "ir.actions.act_window",
            name: conf.name,
            res_model: conf.res_model,
            view_mode: "list,form",
            views: [[false, "list"], [false, "form"]],
            domain: conf.domain,
            target: "current",
        });
    }

    // -----------------------------------------------------------------
    // Constructibility actions (legacy — section deplacee Magasin)
    // -----------------------------------------------------------------
    async onConstructibilityAction(payload) {
        if (!payload || !payload.kind) return;
        // L'edition de seuils est desormais geree par DashboardThresholdsPopup
        // directement dans le composant DashboardConstructibility (Sprint 5
        // finition #3 — remplace window.prompt). Le composant fils nous notifie
        // via "thresholds_saved" pour qu'on rafraichisse le payload.
        if (payload.kind === "thresholds_saved") {
            await this._fetchPayload();
            return;
        }
        if (payload.kind === "launch_reconstruction") {
            try {
                const action = await this.orm.call("engine.dashboard", "open_reconstruction_wizard",
                    [payload.product_tmpl_id || null]);
                if (action) this.action.doAction(action);
            } catch (e) {
                this.notification.add("Wizard de reconstruction indisponible", { type: "warning" });
            }
        }
    }

    // -----------------------------------------------------------------
    // Filtre conseiller (Sprint 5 finition #2)
    // -----------------------------------------------------------------
    async onAdvisorChange(value) {
        this.state.selectedAdvisor = value;
        this._schedulePrefsSync();
        await this._fetchPayload();
    }

    // -----------------------------------------------------------------
    // Keyboard shortcuts
    // -----------------------------------------------------------------
    _onKeyDown(ev) {
        if (!ev) return;
        const isCtrl = ev.ctrlKey || ev.metaKey;
        if (isCtrl && (ev.key === "k" || ev.key === "K")) {
            ev.preventDefault();
            const el = document.querySelector(".grev-dash-search-input");
            if (el) el.focus();
            return;
        }
        if (isCtrl && (ev.key === "b" || ev.key === "B")) {
            ev.preventDefault();
            this.onScanOpen();
            return;
        }
        if (ev.key === "Escape") {
            this.state.searchOpen = false;
            if (this.state.scanOpen) this.state.scanOpen = false;
        }
    }

    // -----------------------------------------------------------------
    // Display helpers
    // -----------------------------------------------------------------
    get tabCounts() {
        return (this.state.data && this.state.data.tab_counts) || {};
    }

    get kpis() {
        return (this.state.data && this.state.data.kpis) || {};
    }

    get alerts() {
        return (this.state.data && this.state.data.alerts) || [];
    }

    get stageBuckets() {
        return (this.state.data && this.state.data.stage_buckets) || {};
    }

    // Sprint 14.24 Lot 2.1 — vendeurs avec leurs stats sur l'onglet general
    get vendors() {
        return (this.state.data && this.state.data.vendors) || [];
    }

    get lastRefreshLabel() {
        const d = this.state.lastRefresh;
        if (!d) return "—";
        const hh = String(d.getHours()).padStart(2, "0");
        const mm = String(d.getMinutes()).padStart(2, "0");
        return `${hh}:${mm}`;
    }
}

export { DashboardCommercial };
