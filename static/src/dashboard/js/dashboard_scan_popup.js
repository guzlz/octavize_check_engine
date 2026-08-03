/** @odoo-module **/
// Popup scan barcode.

import { Component, useState, useRef, useEffect } from "@odoo/owl";

export class DashboardScanPopup extends Component {
    static template = "octavize_check_engine.DashboardScanPopup";
    static props = {
        open: Boolean,
        onClose: Function,
        onSubmit: Function,
    };

    setup() {
        this.state = useState({ value: "" });
        this.inputRef = useRef("scanInput");
        useEffect(
            (open, el) => {
                if (open && el) {
                    setTimeout(() => el.focus(), 50);
                }
            },
            () => [this.props.open, this.inputRef.el],
        );
    }

    onInput(ev) {
        this.state.value = ev && ev.target ? ev.target.value : "";
    }

    onKeydown(ev) {
        if (ev.key === "Enter") {
            ev.preventDefault();
            this.submit();
        }
    }

    submit() {
        const v = (this.state.value || "").trim();
        if (!v) return;
        this.props.onSubmit(v);
        this.state.value = "";
    }

    close() {
        this.state.value = "";
        this.props.onClose();
    }
}
