from odoo.http import request

from odoo.addons.sale.controllers.product_configurator import (
    SaleProductConfiguratorController,
)


class EngineProductConfiguratorController(SaleProductConfiguratorController):

    def _get_product_information(
        self, product_template, combination, currency, pricelist, so_date, **kwargs
    ):
        values = super()._get_product_information(
            product_template, combination, currency, pricelist, so_date, **kwargs
        )
        motor_categ = request.env.ref(
            'octavize_check_engine.category_engine_motor', raise_if_not_found=False,
        )
        if motor_categ and str(motor_categ.id) in (product_template.categ_id.parent_path or "").split("/"):
            values['attribute_lines'] = [
                al for al in values['attribute_lines']
                if al['create_variant'] != 'no_variant'
            ]
        return values
