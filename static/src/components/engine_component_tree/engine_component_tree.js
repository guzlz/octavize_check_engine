/** @odoo-module **/
// v19.0.38.127.0 — Widget arbre REPLIABLE multiniveau pour l'onglet « Composants »
// de l'OF (façon worktree BOM). Lit le champ JSON component_tree_data (liste plate
// node_key/parent_node_key/level) et affiche : Composant (indenté, repliable) /
// Qté BOM / Qté sur chariot / Statut. Replié par défaut + « Tout déplier/replier ».
import { Component, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

export class EngineComponentTree extends Component {
    static template = "octavize_check_engine.EngineComponentTree";
    static props = { ...standardFieldProps };

    setup() {
        this.state = useState({ expandAll: true, expandedNodes: {} });
    }

    get rawRecords() {
        const data = this.props.record.data[this.props.name];
        return Array.isArray(data) ? data : [];
    }

    get treeData() {
        const records = this.rawRecords;
        if (!records.length) {
            return [];
        }
        const items = records.map((d) => ({ ...d, children: [], hasChildren: false }));
        const parents = new Set(items.map((i) => i.parent_node_key).filter((k) => k));
        for (const it of items) {
            it.hasChildren = parents.has(it.node_key);
        }
        const byParent = {};
        for (const it of items) {
            const k = it.parent_node_key || "";
            (byParent[k] = byParent[k] || []).push(it);
        }
        const build = (key) =>
            (byParent[key] || [])
                .sort((a, b) => a.sequence - b.sequence)
                .map((it) => ({
                    ...it,
                    children: it.hasChildren ? build(it.node_key) : [],
                }));
        return build("");
    }

    isNodeFolded(key) {
        const override = this.state.expandedNodes[key];
        if (override === undefined) {
            return !this.state.expandAll;
        }
        return !override;
    }

    toggleNode(key) {
        this.state.expandedNodes[key] = this.isNodeFolded(key);
    }

    toggleExpandAll() {
        this.state.expandAll = !this.state.expandAll;
        this.state.expandedNodes = {};
    }

    fmt(q) {
        if (q === null || q === undefined) {
            return "0";
        }
        return (Math.round(parseFloat(q) * 100) / 100).toString();
    }

    statusClass(status) {
        return {
            to_keep: "text-bg-success",
            to_repair: "text-bg-warning",
            repaired: "text-bg-info",
            to_scrap: "text-bg-danger",
            posed: "text-bg-primary",
        }[status] || "text-bg-secondary";
    }
}

export const engineComponentTreeField = {
    component: EngineComponentTree,
    supportedTypes: ["json"],
};

registry.category("fields").add("engine_component_tree", engineComponentTreeField);
