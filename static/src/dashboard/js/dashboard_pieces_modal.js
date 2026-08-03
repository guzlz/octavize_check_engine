/** @odoo-module **/
// Modale OWL : detail des pieces d'un dossier filtre par status
// (to_order / to_repair / ready). Permet de creer une RFQ a la volee.

import { Component, useState } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";

const STATUS_LABELS = {
    to_order:  "À commander",
    to_repair: "À réparer",
    ready:     "Prêtes",
};

export class DashboardPiecesModal extends Component {
    static template = "octavize_check_engine.DashboardPiecesModal";
    static props = {
        dossierId: Number,
        dossierName: { type: String, optional: true },
        status: String,
        onClose: Function,
    };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.state = useState({
            pieces: [],
            loading: true,
            error: null,
        });
        this._load();
    }

    get statusLabel() {
        return STATUS_LABELS[this.props.status] || this.props.status;
    }

    async _load() {
        this.state.loading = true;
        try {
            const pieces = await this.orm.call(
                "engine.dashboard",
                "get_pieces_detail",
                [this.props.dossierId, this.props.status],
            );
            this.state.pieces = Array.isArray(pieces) ? pieces : [];
        } catch (e) {
            this.state.pieces = [];
            this.state.error = (e && e.message) || "Erreur de chargement";
        } finally {
            this.state.loading = false;
        }
    }

    async createRfq(piece) {
        if (!piece || !piece.product_id) return;
        try {
            const res = await this.orm.call(
                "engine.dashboard",
                "create_rfq_for_piece",
                [this.props.dossierId, piece.product_id],
            );
            this.notification.add("RFQ brouillon créée", { type: "success" });
            if (res && res.action) {
                this.action.doAction(res.action);
            }
            this.props.onClose();
        } catch (e) {
            this.notification.add("Erreur lors de la création de la RFQ", { type: "danger" });
        }
    }

    close() {
        this.props.onClose();
    }

    onBackdropClick(ev) {
        if (ev && ev.target === ev.currentTarget) {
            this.close();
        }
    }
}
