/** @odoo-module **/

import { Component } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";
import { CharField, charField } from "@web/views/fields/char/char_field";
import { ManualBarcodeScanner } from "@barcodes/components/manual_barcode";
import { useService } from "@web/core/utils/hooks";

export class CharScannerField extends Component {
    static template = "octavize_check_engine.CharScannerField";
    static components = { CharField };
    static props = { ...CharField.props };

    setup() {
        this.dialog = useService("dialog");
        this.notification = useService("notification");
    }

    onClickScan() {
        this.dialog.add(ManualBarcodeScanner, {
            facingMode: "environment",
            onResult: (barcode) => {
                if (barcode) {
                    this.props.record.update({ [this.props.name]: barcode });
                }
            },
            onError: (error) => {
                this.notification.add(
                    error.message || _t("Could not scan barcode"),
                    { type: "warning" }
                );
            },
            placeholder: _t("Enter the barcode..."),
        });
    }
}

registry.category("fields").add("char_scanner", {
    ...charField,
    component: CharScannerField,
});
