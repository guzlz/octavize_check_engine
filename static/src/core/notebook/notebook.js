/** @odoo-module **/

import { _t } from "@web/core/l10n/translation";
import { Notebook } from "@web/core/notebook/notebook";
import { patch } from "@web/core/utils/patch";

/**
 * Patch Notebook prototype to add tooltip getter for BOM Structure tab.
 * Imported from bjet_mrp_bom_structure (LGPL-3), rebranded oct_*.
 */
patch(Notebook.prototype, {
    get octBomStructureTooltip() {
        return _t(
            "Displays the complete multi-level Bill of Materials structure. " +
            "Includes all components and sub-components from all BOM levels, " +
            "allowing you to quickly review the full material breakdown."
        );
    },
});
