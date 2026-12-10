from CTFd.plugins import register_admin_plugin_menu_bar, register_plugin_assets_directory
from CTFd.plugins.challenges import CHALLENGE_CLASSES
from CTFd.plugins.l3mon_core.versions import check_ctfd_version
from CTFd.plugins.migrations import upgrade


def load(app):
    check_ctfd_version()
    from .admin import admin
    from .player import TeamStatic, files, protect_submission

    upgrade(plugin_name="l3mon_dynamic_manager")
    CHALLENGE_CLASSES[TeamStatic.id] = TeamStatic
    app.register_blueprint(admin)
    app.register_blueprint(files)
    app.before_request(protect_submission)
    register_plugin_assets_directory(app, base_path="/plugins/l3mon_dynamic_manager/assets/")
    register_admin_plugin_menu_bar("Dynamic Challenge Manager", "/admin/dynamic-challenges")
