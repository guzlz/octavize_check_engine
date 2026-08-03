/** @odoo-module **/

import { Component, useState, onWillStart, onWillUpdateProps, onPatched } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";

export class OctBomStructureTree extends Component {
    static template = "octavize_check_engine.OctBomStructureTree";
    static props = {
        ...standardFieldProps,
    };

    setup() {
        // Detect if we're on BOM form (no stock moves) or MO form (has stock moves).
        // engine.bom (recette custom refonte) se comporte comme une BOM.
        // v19.0.38.39.0 (drop mrp) : 'mrp.bom' retiré (modèle désinstallé).
        this.isBomForm = ['engine.bom'].includes(this.props.record.resModel);

        this.state = useState({
            // v19.0.38.74.0 (retour Augustin) : arbre REPLIÉ par défaut.
            // expandAll = défaut suivi par tous les noeuds ; expandedNodes =
            // surcharges explicites par noeud (clic). Le bouton « Tout déplier /
            // replier » de l'en-tête + le clic par noeud permettent de descendre
            // jusqu'au dernier niveau quand on veut.
            expandAll: false,
            expandedNodes: {},
            columnVisibility: this._getInitialColumnVisibility(),
            showColumnMenu: false,
            loading: true,
            rawRecords: [],
        });
        this.actionService = useService("action");
        this.orm = useService("orm");

        // Track last loaded resId to detect when we need to reload
        this.lastLoadedResId = null;

        onWillStart(() => this._loadData());
        onWillUpdateProps((nextProps) => {
            // Reload via RPC only when record ID changes (navigating to different MO/BOM)
            if (nextProps.record.resId !== this.props.record.resId) {
                this._loadData(nextProps);
            }
        });
        onPatched(() => {
            // After component patches, check if we need to load data
            // This catches the case when form switches from create to edit mode
            const resId = this.props.record.resId;
            if (resId && resId !== this.lastLoadedResId && !this.state.loading) {
                this._loadData();
            }
        });
    }

    /**
     * Get raw records data.
     * For MO form: read directly from cached field (oct_bom_structure_data) for immediate updates after save.
     * For BOM form or as fallback: read from state (populated via RPC).
     */
    get _rawRecordsData() {
        // For MO form: prefer cached field data for immediate sync after save
        if (!this.isBomForm) {
            const cachedData = this.props.record.data.oct_bom_structure_data;

            if (Array.isArray(cachedData) && cachedData.length > 0) {
                return cachedData;
            }
        }

        // BOM form or fallback for old MOs without cache
        return this.state.rawRecords;
    }

    async _loadData(props = null) {
        const currentProps = props || this.props;
        const record = currentProps.record;
        const resModel = record.resModel;
        const resId = record.resId;

        if (!resId) {
            this.state.rawRecords = [];
            this.state.loading = false;
            this.lastLoadedResId = null;
            return;
        }

        this.state.loading = true;
        this.lastLoadedResId = resId;

        try {
            // For MO form: check if cached field has data (no RPC needed)
            // _rawRecordsData getter will read from the cached field
            if (!this.isBomForm) {
                const cachedData = record.data.oct_bom_structure_data;
                if (Array.isArray(cachedData) && cachedData.length > 0) {
                    // Cache has data - no need for RPC, getter will use cached field
                    this.state.rawRecords = [];
                    this.state.loading = false;
                    return;
                }
                // Cache is empty - fallback to RPC for old MOs
            }

            // BOM form (always) or MO form with empty cache: use RPC
            const data = await this.orm.call(
                resModel,
                "oct_get_bom_structure_data",
                [resId],
                {},
            );

            this.state.rawRecords = data || [];
        } catch (error) {
            console.error("BOM structure load error:", error);
            this.state.rawRecords = [];
        }
        this.state.loading = false;
    }

    /**
     * Get localStorage key for column visibility based on form type.
     * Different keys for BOM and MO forms allow separate preferences.
     */
    get _storageKey() {
        return this.isBomForm
            ? 'octavize.bom_structure.columns.bom'
            : 'octavize.bom_structure.columns.mo';
    }

    /**
     * Get default column visibility based on form type.
     * @returns {Object} Default visibility settings
     */
    _getDefaultColumnVisibility() {
        return {
            // Category visible by default on BOM form, hidden on MO form
            category: this.isBomForm,
            // Stock.move related columns - only available on MO form
            toConsume: !this.isBomForm,
            forecast: !this.isBomForm,
            quantity: true,
            uom: true,
        };
    }

    /**
     * Get initial column visibility, merging saved preferences with defaults.
     * Saved preferences take precedence, but defaults fill any missing columns.
     * @returns {Object} Column visibility settings
     */
    _getInitialColumnVisibility() {
        const defaults = this._getDefaultColumnVisibility();
        const saved = this._loadSavedColumnVisibility();

        if (!saved) {
            return defaults;
        }

        // Merge: defaults provide all keys, saved overrides existing ones
        // This ensures new columns (added in future) get defaults
        return { ...defaults, ...saved };
    }

    /**
     * Load saved column visibility from localStorage.
     * @returns {Object|null} Saved visibility or null if not found/invalid
     */
    _loadSavedColumnVisibility() {
        try {
            const stored = localStorage.getItem(this._storageKey);

            if (!stored) {
                return null;
            }

            const parsed = JSON.parse(stored);

            // Validate it's a non-null object
            if (typeof parsed !== 'object' || parsed === null) {
                return null;
            }

            return parsed;

        } catch (error) {
            console.warn('BOM Structure: Failed to load column preferences:', error);
            return null;
        }
    }

    /**
     * Save current column visibility to localStorage.
     */
    _saveColumnVisibility() {
        try {
            localStorage.setItem(
                this._storageKey,
                JSON.stringify(this.state.columnVisibility)
            );
        } catch (error) {
            console.warn('BOM Structure: Failed to save column preferences:', error);
        }
    }

    /**
     * Toggle column visibility and persist the change.
     * @param {string} column - Column key to toggle
     */
    toggleColumn(column) {
        this.state.columnVisibility[column] = !this.state.columnVisibility[column];
        this._saveColumnVisibility();
    }

    /**
     * Toggle column menu dropdown visibility.
     */
    toggleColumnMenu() {
        this.state.showColumnMenu = !this.state.showColumnMenu;
    }

    /**
     * Check if a column is visible.
     * @param {string} column - Column key
     * @returns {boolean}
     */
    isColumnVisible(column) {
        return this.state.columnVisibility[column];
    }

    /**
     * Open a record in form view.
     * @param {string} model - The model name (e.g., 'product.product')
     * @param {number} resId - The record ID
     */
    openRecord(model, resId) {
        if (!resId) return;

        this.actionService.doAction({
            type: "ir.actions.act_window",
            res_model: model,
            res_id: resId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    /**
     * v19.0.38.191.0 — Édition canonique de la sous-BOM d'un nœud
     * (sous-ensemble/kit) en MODALE, depuis l'arbre du parent. On ouvre le form
     * natif engine.bom (liste « Composants » canonique, save/discard natifs) sans
     * quitter le parent ; à la fermeture, l'arbre se recharge pour refléter les
     * changements (qté, lignes ajoutées/retirées). Lecture seule sur l'arbre
     * conservée : l'édition reste 100 % le form natif, pas d'écriture inline.
     * @param {number} bomId - engine.bom du sous-ensemble.
     */
    openSubBom(bomId) {
        if (!bomId) return;

        this.actionService.doAction(
            {
                type: "ir.actions.act_window",
                res_model: "engine.bom",
                res_id: bomId,
                views: [[false, "form"]],
                target: "new",
            },
            { onClose: () => this._loadData() },
        );
    }

    /**
     * Transform a single raw RPC record into a tree item object.
     * @param {Object} data - Raw record data from RPC
     * @param {number} idx - Index for generating unique ID
     * @returns {Object} Tree item object
     */
    _transformRecordToItem(data, idx) {
        const productName = data.product_name || '';
        const productDefaultCode = data.product_default_code || '';
        const displayName = productDefaultCode
            ? `[${productDefaultCode}] ${productName}`
            : productName;

        return {
            id: `item_${idx}`,
            productId: data.product_id || 0,
            productName: productName,
            productDefaultCode: productDefaultCode,
            displayName: displayName,
            categoryId: data.product_categ_id || 0,
            categoryName: data.product_categ_name || '',
            quantity: data.quantity || 0,
            productUomQty: data.product_uom_qty || data.quantity || 0,
            shouldConsumeQty: data.should_consume_qty || 0,
            forecastAvailability: data.forecast_availability || 0,
            isStorable: data.is_storable || false,
            uomId: data.product_uom_id || 0,
            uomName: data.product_uom_name || '',
            level: data.level || 0,
            parentProductId: data.parent_product_id || 0,
            nodeKey: data.node_key || '',
            parentNodeKey: data.parent_node_key || '',
            bomLineId: data.bom_line_id || 0,
            sequence: data.sequence || idx,
            childBomId: data.child_bom_id || 0,
            forecastExpectedDate: data.forecast_expected_date || null,
            dateDeadline: data.date_deadline || null,
            state: data.state || 'draft',
            children: [],
            hasChildren: false,
        };
    }

    /**
     * Mark items that have children (are parent BOMs).
     * Mutates items in place by setting hasChildren flag.
     * Uses nodeKey for unique parent identification.
     * @param {Array} items - Array of tree items
     */
    _markItemsWithChildren(items) {
        const parentNodeKeys = new Set(
            items.map(i => i.parentNodeKey).filter(key => key !== '')
        );

        for (const item of items) {
            item.hasChildren = parentNodeKeys.has(item.nodeKey);
        }
    }

    /**
     * Group items by their parentNodeKey for tree building.
     * Uses hierarchical key-based grouping for unique parent identification.
     * @param {Array} items - Array of tree items
     * @returns {Object} Map of parentNodeKey -> array of child items
     */
    _groupItemsByParent(items) {
        const byParent = {};

        for (const item of items) {
            const parentKey = item.parentNodeKey;

            if (!byParent[parentKey]) {
                byParent[parentKey] = [];
            }

            byParent[parentKey].push(item);
        }

        return byParent;
    }

    /**
     * Find the root parent key for building the tree.
     * Root items have parentNodeKey === ''.
     * @param {Object} byParent - Items grouped by parentNodeKey
     * @returns {string} Root parent key ('' for root level items)
     */
    _findRootParentId(byParent) {
        if (byParent['']?.length) {
            return '';
        }

        return null;
    }

    /**
     * Recursively build tree structure from grouped items.
     * Uses nodeKey for unique parent identification.
     * @param {Object} byParent - Items grouped by parentNodeKey
     * @param {string} parentNodeKey - Parent node key to build from
     * @returns {Array} Array of tree items with nested children
     */
    _buildTreeRecursive(byParent, parentNodeKey) {
        const children = byParent[parentNodeKey] || [];

        return children
            .sort((a, b) => a.sequence - b.sequence)
            .map(item => ({
                ...item,
                children: item.hasChildren ? this._buildTreeRecursive(byParent, item.nodeKey) : [],
            }));
    }

    /**
     * Build hierarchical tree structure from flat records.
     * Orchestrates helper methods to transform and structure data.
     */
    get treeData() {
        const records = this._rawRecordsData;
        if (!records?.length) return [];

        const items = records.map((data, idx) => this._transformRecordToItem(data, idx));

        this._markItemsWithChildren(items);

        const byParent = this._groupItemsByParent(items);

        const rootParentKey = this._findRootParentId(byParent);

        if (rootParentKey === null) {
            return items.sort((a, b) => a.sequence - b.sequence);
        }

        return this._buildTreeRecursive(byParent, rootParentKey);
    }

    isNodeFolded(nodeId) {
        // Lecture DIRECTE de la valeur (get tracké par la réactivité OWL) pour
        // établir la dépendance même quand la clé n'existe pas encore — sinon
        // un hasOwnProperty court-circuiterait et le clic ne re-rendrait pas le
        // noeud. undefined = pas de surcharge → on suit le défaut expandAll.
        const override = this.state.expandedNodes[nodeId];
        if (override === undefined) {
            return !this.state.expandAll;
        }
        return !override;
    }

    toggleNode(nodeId) {
        // Bascule relative à l'état affiché courant (gère le cas sans surcharge).
        this.state.expandedNodes[nodeId] = this.isNodeFolded(nodeId);
    }

    toggleExpandAll() {
        // Tout déplier / tout replier : on inverse le défaut et on efface les
        // surcharges par noeud pour que tout suive.
        this.state.expandAll = !this.state.expandAll;
        this.state.expandedNodes = {};
    }

    formatQuantity(qty) {
        if (qty === null || qty === undefined) return '0.00';

        return parseFloat(qty).toFixed(2);
    }

    /**
     * Translated "Available" label for forecast widget.
     */
    get availableLabel() {
        return _t("Available");
    }

    /**
     * Translated "Not Available" label for forecast widget.
     */
    get notAvailableLabel() {
        return _t("Not Available");
    }

    /**
     * Translated "Exp" (Expected) label prefix for forecast widget.
     */
    get expectedLabel() {
        return _t("Exp");
    }

    /**
     * Format ISO datetime string to localized date for display.
     * @param {string|null} isoDatetime - ISO datetime string
     * @returns {string} Formatted date or empty string
     */
    formatExpectedDate(isoDatetime) {
        if (!isoDatetime) return '';

        try {
            const date = new Date(isoDatetime);

            // Use browser's locale for date formatting (date only, no time)
            return date.toLocaleDateString();
        } catch {
            return '';
        }
    }

    /**
     * Check if forecast expected date is later than deadline (late).
     * @param {string|null} forecastExpectedDate - ISO datetime
     * @param {string|null} dateDeadline - ISO datetime
     * @returns {boolean} True if late
     */
    isForecastLate(forecastExpectedDate, dateDeadline) {
        if (!forecastExpectedDate || !dateDeadline) return false;

        try {
            return new Date(forecastExpectedDate) > new Date(dateDeadline);

        } catch {
            return false;
        }
    }

    /**
     * Open the Forecast Report for the product.
     * @param {Event} ev - Click event
     * @param {Object} item - Tree item with product data
     * 
     */
    async openForecastReport(ev, item) {
        ev.preventDefault();
        ev.stopPropagation();
        if (!item.productId) {
            return;
        }

        const action = await this.orm.call(
            "product.product",
            "action_product_forecast_report",
            [item.productId],
        );
        // Set context required by StockForecasted component
        action.context = {
            active_id: item.productId,
            active_model: 'product.product',
        };
        this.actionService.doAction(action);
    }
}

export const octBomStructureTreeField = {
    component: OctBomStructureTree,
    supportedTypes: ["integer", "char", "boolean", "json"],
};

registry.category("fields").add("oct_bom_structure_tree", octBomStructureTreeField);
