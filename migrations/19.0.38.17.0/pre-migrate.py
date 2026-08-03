"""v19.0.38.17.0 (drop mrp — étape E) — nettoyage mail AVANT retrait des shells mrp.

Les modèles custom mrp_*.py héritaient mail.thread → ~211 mail.message + suivis +
followers sur des records mrp (mrp.unbuild, mrp.routing.workcenter, mrp.bom,
mrp.workcenter). Au retrait de ces modèles, la cascade de suppression ORM passe
par l'override `account` sur mail.message et bute en MissingError (accès à un
message déjà supprimé dans le même batch). On purge ces données mail EN SQL BRUT
(donc sans trigger ORM/account) AVANT le rebuild. Ces messages partent de toute
façon à l'uninstall de mrp.
"""


def _table(cr, name):
    cr.execute("SELECT 1 FROM information_schema.tables WHERE table_name = %s", (name,))
    return bool(cr.fetchone())


def migrate(cr, version):
    # 1. Tables filles qui pointent vers mail_message (FK) — vider d'abord.
    msg_filter = "model LIKE 'mrp.%%' OR model IS NULL"
    for child, fk in (
        ("mail_tracking_value", "mail_message_id"),
        ("mail_notification", "mail_message_id"),
        ("mail_message_res_partner_rel", "mail_message_id"),
        ("mail_message_reaction", "message_id"),
    ):
        if _table(cr, child):
            cr.execute(
                'DELETE FROM "%s" WHERE "%s" IN '
                "(SELECT id FROM mail_message WHERE %s)" % (child, fk, msg_filter)
            )
    # 2. Les messages eux-mêmes (mrp.* + orphelins model NULL).
    cr.execute("DELETE FROM mail_message WHERE model LIKE 'mrp.%' OR model IS NULL")
    # 3. Followers / activités sur les modèles mrp.
    if _table(cr, "mail_followers"):
        cr.execute("DELETE FROM mail_followers WHERE res_model LIKE 'mrp.%'")
    if _table(cr, "mail_activity"):
        cr.execute("DELETE FROM mail_activity WHERE res_model LIKE 'mrp.%'")
    # 4. RÉFÉRENCES PENDANTES : suivis/notifs pointant un mail.message DÉJÀ
    #    supprimé (ex. tracking_value -> message 32015 inexistant). L'override
    #    account les charge et bute en MissingError. On purge tout orphelin.
    cr.execute(
        "DELETE FROM mail_tracking_value "
        "WHERE mail_message_id IS NOT NULL "
        "AND mail_message_id NOT IN (SELECT id FROM mail_message)"
    )
    if _table(cr, "mail_notification"):
        cr.execute(
            "DELETE FROM mail_notification "
            "WHERE mail_message_id NOT IN (SELECT id FROM mail_message)"
        )
