from odoo import fields, models


class EngineDashboardNotificationState(models.Model):
    _name = "engine.dashboard.notification.state"
    _description = "Etat lu/non-lu des notifications dashboard"
    _rec_name = "scope"

    user_id = fields.Many2one(
        "res.users",
        required=True,
        index=True,
        ondelete="cascade",
        default=lambda self: self.env.user,
    )
    scope = fields.Char(required=True, index=True)
    fingerprint = fields.Char(default="")
    last_seen_date = fields.Datetime()

    _sql_constraints = [
        (
            "uniq_dashboard_notification_user_scope",
            "unique(user_id, scope)",
            "Un etat de notification existe deja pour cet utilisateur et ce scope.",
        ),
    ]


class EngineDashboardElementReadState(models.Model):
    """Etat lu/non-lu par enregistrement individuel.

    Augustin 2026-05-03 : ajout pastilles sur les elements eux-memes (cards
    OF, dossiers, WO, chariots, etc.). Une pastille par element (pas de
    compteur sur l'element), le compteur monte sur le chip parent =
    nombre d'elements non lus dans le scope.

    Un element est non-lu si :
      - L'utilisateur ne l'a jamais vu (pas d'entree pour ce user/model/id)
      - OU son `write_date` a evolue depuis `last_seen_write_date`
        (ex : changement de state, planification, assignation utilisateur)

    L'auto-mark se fait cote frontend apres 1.5s de visibilite (cf.
    `engine.dashboard.mark_elements_read`).
    """

    _name = "engine.dashboard.element.read.state"
    _description = "Etat lu/non-lu par enregistrement dashboard"
    _rec_name = "res_model"

    user_id = fields.Many2one(
        "res.users",
        required=True,
        index=True,
        ondelete="cascade",
        default=lambda self: self.env.user,
    )
    res_model = fields.Char(required=True, index=True)
    res_id = fields.Integer(required=True, index=True)
    last_seen_date = fields.Datetime(default=fields.Datetime.now)
    last_seen_write_date = fields.Datetime(
        help="Le write_date du record au moment de la lecture. "
             "Permet de re-marquer l'element en non-lu si modifie depuis.",
    )

    _sql_constraints = [
        (
            "uniq_element_read_state_user_model_id",
            "unique(user_id, res_model, res_id)",
            "Un etat lu/non-lu existe deja pour cet utilisateur et cet enregistrement.",
        ),
    ]
