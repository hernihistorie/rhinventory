import mimetypes
import typing
import urllib.parse

from flask import Flask, current_app, redirect, url_for, send_file, send_from_directory, Response, abort, request, session, jsonify, g
from markupsafe import Markup
import sentry_sdk
from flask_login import current_user, login_required, login_user, logout_user
from flask_admin.menu import BaseMenu, MenuView
from flask_bootstrap import Bootstrap5
import flask_sqlalchemy.record_queries
import markdown
import msgspec
from werkzeug.exceptions import ServiceUnavailable
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.wrappers.response import Response

from rhinventory.event_store.event_store import EventNamespaceName, EventStore
from rhinventory.extensions import db, admin, github, login_manager
from rhinventory.files import store_health
from rhinventory.files.store_health import FileStoreUnavailable
from rhinventory.admin import CustomIndexView, add_admin_views
from rhinventory.db import User, File
from rhinventory.admin_views.utils import visible_to_current_user
from rhinventory.util import safe_next_path

from rhinventory.models.entities import Organization
from rhinventory.models.enums import Privacy

from rhinventory.models.label_printer import LabelPrinter, LabelPrinterMethod
from rhinventory.models.user import AnynomusUser

add_admin_views(admin)


def send_stored_file(file: File, path: str, full_path: str, etag: str | bool) -> Response:
    """Send `path` from `file`'s store, through nginx if it serves that store.

    Sending a large file through Flask ties up a gunicorn thread for the whole download.
    nginx instead gets an empty response with an `X-Accel-Redirect` header, and serves
    the file from an internal location itself, including range requests and conditional
    requests with its own `ETag` and `Last-Modified`.

    The file is first looked up with a timeout, so that neither a gunicorn thread nor an
    nginx worker (which would block every site it serves) waits on a store that is down.
    This raises `FileStoreUnavailable` if it is, and 404s if the file is missing.
    """
    try:
        store_health.store_health().stat(file.storage, full_path)
    except FileNotFoundError:
        abort(404)

    location = current_app.config['X_ACCEL_REDIRECT_LOCATIONS'].get(file.storage.value)
    if location is None:
        return send_file(full_path, etag=etag)

    # nginx passes Content-Type and Cache-Control on, but would otherwise
    # guess the type itself, so set them the same as send_file does
    mimetype, encoding = mimetypes.guess_type(path)
    response = Response(mimetype=mimetype or 'application/octet-stream')
    if encoding is not None:
        response.headers['Content-Encoding'] = encoding
    response.cache_control.no_cache = True
    # nginx decodes the URI, so file names can contain characters such as '?' and '%'
    response.headers['X-Accel-Redirect'] = location.rstrip('/') + '/' + urllib.parse.quote(path)
    return response

def create_app(config_object='rhinventory.config'):
    if isinstance(config_object, str):
        config_object = __import__(config_object, globals(), locals(), ['config'], 0)

    if config_object.SENTRY_DSN:
        print("Initializing Sentry")
        sentry_sdk.init(
            config_object.SENTRY_DSN,
            # Set traces_sample_rate to 1.0 to capture 100%
            # of transactions for performance monitoring.
            traces_sample_rate=0.0,
            # Set profiles_sample_rate to 1.0 to profile 100%
            # of sampled transactions.
            # We recommend adjusting this value in production.
            profiles_sample_rate=0.0,
        )
    else:
        print("Not initializing Sentry")

    app = Flask(__name__.split('.')[0], template_folder='templates')
    app.config.from_object(config_object)

    # Lets a proxy serve rhinventory under a path prefix, such as herniarchiv.cz
    # embedding it (see "Embedding" in README.md).  Only the prefix is trusted.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=0, x_proto=0, x_prefix=1)

    app.config.SQLALCHEMY_RECORD_QUERIES = True
    db.init_app(app)
    store_health.init_app(app)
    admin.init_app(app,
        index_view=CustomIndexView(
            name='Úvod',
            url='/'
        )
    )
    # flask-admin caches menu URLs from the first request, but they depend on
    # the request's X-Forwarded-Prefix
    def disable_menu_url_cache(items: list[BaseMenu]):
        for item in items:
            if isinstance(item, MenuView):
                item._cache = False
            disable_menu_url_cache(item._children)
    disable_menu_url_cache(admin._menu)
    github.init_app(app)
    login_manager.init_app(app)
    login_manager.anonymous_user = AnynomusUser
    
    #files_blueprint = Blueprint('files', __name__, static_url_path='/files', static_folder=app.config['FILES_DIR'])
    #app.register_blueprint(files_blueprint)

    # Not via SEND_FILE_MAX_AGE_DEFAULT, which would also apply to /files and labels
    @app.after_request
    def cache_static(response: Response) -> Response:
        if request.endpoint == 'static' and response.status_code < 400:
            response.cache_control.no_cache = None
            response.cache_control.public = True
            response.cache_control.max_age = 4 * 60 * 60
        return response

    bootstrap = Bootstrap5(app)

    from rhinventory.public_blueprints.magdb import magdb_bp
    app.register_blueprint(magdb_bp)
    from rhinventory.event_store.views import event_store_bp
    app.register_blueprint(event_store_bp)
    from rhinventory.admin_views.publicize import publicize_bp
    app.register_blueprint(publicize_bp)
    from rhinventory.admin_views.selection import selection_bp
    app.register_blueprint(selection_bp)
    from rhinventory.labels.views import labels_bp
    app.register_blueprint(labels_bp)

    # Supports multiple query args with the same key.
    def url_for_here(**changed_args):
        args = request.args.to_dict(flat=False)
        args.update(request.view_args)
        args.update(changed_args)
        return url_for(request.endpoint, **args)

    app.jinja_env.globals['url_for_here'] = url_for_here

    # For root-relative URLs not built by url_for, e.g. ones stored in the database
    def site_url(url: str) -> str:
        if url.startswith('/') and not url.startswith('//'):
            return request.script_root + url
        return url

    app.jinja_env.filters['site_url'] = site_url

    def canonical_url(endpoint: str, **values) -> str:
        """Absolute URL of a page for search engines and link previews.  Public pages
        are on herniarchiv.cz if HAWEB_INVENTORY_URL is set, as visitors who are not
        logged in are redirected there."""
        haweb_url = app.config.get('HAWEB_INVENTORY_URL')
        if haweb_url:
            path = url_for(endpoint, **values).removeprefix(request.script_root)
            return haweb_url.rstrip('/') + path
        return url_for(endpoint, _external=True, **values)

    app.jinja_env.globals['canonical_url'] = canonical_url

    md = markdown.Markdown(extensions=['meta'])
    app.jinja_env.filters['markdown'] = lambda text: Markup(md.convert(text))

    def hhprint_url(codes: str | list[str] | None = None) -> str:
        if isinstance(codes, str):
            codes = [codes]
        
        label_printer: LabelPrinter | None = None
        if current_user.is_authenticated:
            label_printer = current_user.label_printer

        if not label_printer:
            label_printer = db.session.query(LabelPrinter).filter(LabelPrinter.is_default == True).first()

        query: dict[str, str] = {}
        if label_printer:
            assert label_printer.method == LabelPrinterMethod.hhprint

            query.update({
                'printer': label_printer.printer,
                'model': label_printer.model,
                'label': label_printer.label
            })
            if label_printer.backend:
                query['backend'] = label_printer.backend
        if codes:
            query['codes'] = ';'.join(codes)

        return f"hhprint:print?" + urllib.parse.urlencode(query)

    app.jinja_env.globals['hhprint_url'] = hhprint_url

    app.jinja_env.globals['Privacy'] = Privacy
    app.jinja_env.globals['visible_to_current_user'] = visible_to_current_user
    app.jinja_env.globals['str'] = str
    app.jinja_env.globals['EventStore'] = EventStore
    app.jinja_env.globals['EventNamespaceName'] = EventNamespaceName

    # Helper functions for event pretty printing
    def is_msgspec_struct(obj: typing.Any) -> bool:
        """Check if an object is a msgspec Struct."""
        return isinstance(obj, msgspec.Struct)

    def get_struct_fields(obj: msgspec.Struct) -> tuple[str, ...]:
        """Get the field names of a msgspec Struct."""
        return obj.__struct_fields__

    def get_struct_field_value(obj: msgspec.Struct, field_name: str) -> typing.Any:
        """Get the value of a field from a msgspec Struct."""
        return getattr(obj, field_name)

    def get_type_name(obj: typing.Any) -> str:
        """Get the type name of an object."""
        return obj.__class__.__name__

    def get_type_doc(obj: typing.Any) -> str | None:
        """Get the docstring of an object's type."""
        doc = obj.__class__.__doc__
        if doc and doc.strip():
            return doc.strip()
        return None

    app.jinja_env.globals['is_msgspec_struct'] = is_msgspec_struct
    app.jinja_env.globals['get_struct_fields'] = get_struct_fields
    app.jinja_env.globals['get_struct_field_value'] = get_struct_field_value
    app.jinja_env.globals['get_type_name'] = get_type_name
    app.jinja_env.globals['get_type_doc'] = get_type_doc

    @app.context_processor
    def inject_variables():
        return dict(
            isinstance=isinstance,
            list=list,
            request_uri=request.url,
            get_recorded_queries = flask_sqlalchemy.record_queries.get_recorded_queries,
            unavailable_file_stores=store_health.store_health().unavailable_stores(),
        )

    @app.errorhandler(FileStoreUnavailable)
    def file_store_unavailable(e: FileStoreUnavailable):
        return ServiceUnavailable(
            description=f"Files in {e.store.value} can't be reached right now, "
                        "probably because the NAS is down.  Please try again later.",
            retry_after=int(store_health.store_health().retry_after),
        )

    @app.before_request
    def before_request():
        ua = request.headers.get('User-Agent', '')
        if 'meta-webindexer/1.1' in ua:
            abort(403)

        g.debug = app.debug
        g.embedded = request.headers.get('X-Haweb-Embed') == '1'
        theme = request.headers.get('X-Haweb-Theme')
        g.embed_theme = theme if theme in ('light', 'dark') else None
        g.organizations = Organization.query.order_by(Organization.id).all()
        # XXX
        g.current_user_organization_label = 'ha'
        if current_user.organization and current_user.organization.name.lower() == "ucm":
            g.current_user_organization_label = 'ucm'
        

    def should_redirect_to_haweb(response: Response) -> bool:
        """Whether this is a public page that a visitor who isn't logged in should
        browse on herniarchiv.cz instead."""
        return bool(
            app.config.get('HAWEB_INVENTORY_URL')
            and not current_user.is_authenticated
            and not g.get('embedded')
            and request.method in ('GET', 'HEAD')
            and request.blueprint in {view.endpoint for view in admin._views}
            # Not files, downloads, errors or redirects, such as to the login
            and response.status_code == 200
            and response.mimetype == 'text/html'
            # Not htmx or other requests made by a page
            and 'HX-Request' not in request.headers
            and request.headers.get('Sec-Fetch-Dest', 'document') == 'document'
        )

    @app.after_request
    def after_request(response: Response) -> Response:
        if should_redirect_to_haweb(response):
            path = request.full_path if request.query_string else request.path
            # Permanent, so that search engines replace the URL with the one on herniarchiv.cz
            response = redirect(app.config['HAWEB_INVENTORY_URL'].rstrip('/') + path, code=301)
            # Browsers must not keep it, as staff see the page here after logging in
            response.headers['Cache-Control'] = 'no-store'
        # Embedded pages differ, don't let caches mix them up with regular ones
        response.vary.update(('X-Forwarded-Prefix', 'X-Haweb-Embed', 'X-Haweb-Theme', 'Cookie'))
        return response

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, user_id)
    

    @github.access_token_getter
    def token_getter():
        if current_user.is_authenticated:
            return current_user.github_access_token
    
    @app.route('/stats.json')
    @login_required
    def stats_json():
        if not current_user.read_access:
            abort(403)
        from rhinventory.stats import get_stats_table, get_asset_chart_data, get_current_totals, get_latest_public_asset
        return jsonify({
            'stats': get_stats_table(),
            'asset_chart': get_asset_chart_data(),
            'current_totals': get_current_totals(),
            'latest_public_asset': get_latest_public_asset(),
        })

    @app.route('/public-stats.json')
    def public_stats_json():
        """Stats safe to show publicly, e.g. on the herniarchiv.cz homepage."""
        from rhinventory.stats import get_current_totals, get_latest_public_asset
        return jsonify({
            'asset_count': get_current_totals()['assets'],
            'latest_public_asset': get_latest_public_asset(),
        })

    @app.route('/public-search.json')
    def public_search_json():
        """Public assets and tags, which the search on herniarchiv.cz is built from."""
        from rhinventory.public_search import get_public_search_data
        return jsonify(get_public_search_data())

    @app.route('/public-asset/<int:asset_id>.json')
    def public_asset_json(asset_id: int):
        """The public data of an asset, from which herniarchiv.cz renders its page.
        Hidden assets give 404 with `"hidden": true`, so herniarchiv.cz can explain why."""
        from rhinventory.models.asset import Asset
        from rhinventory.public_asset import get_public_asset, is_public
        asset = db.session.get(Asset, asset_id)
        if asset is None:
            return jsonify({'hidden': False}), 404
        if not is_public(asset):
            return jsonify({'hidden': True}), 404
        return jsonify(get_public_asset(asset))

    @app.route('/robots.txt')
    def robots():
        text = """
User-agent: *
Disallow: /login/
Disallow: /asset/export/csv/
Disallow: /*?flt*
Disallow: /*?*&flt*
Disallow: /asset/*?flt*
Disallow: /asset/*?*&flt*

User-agent: meta-externalagent/1.1
Disallow: *


User-agent: meta-externalagent
Disallow: *

User-agent: meta-webindexer/1.1
Disallow: *

User-agent: meta-webindexer
Disallow: *
"""
        return Response(text, mimetype='text/plain')


    @app.route('/github-callback')
    @github.authorized_handler
    def authorized(access_token):
        next_url = session.pop('login_next', None)
        if access_token is None:
            return redirect(url_for('index'))
        
        github_user = github.get('/user', access_token=access_token)

        user = User.query.filter_by(github_id=github_user['id']).first()
        if user is None:
            user = User(github_id=github_user['id'])
            db.session.add(user)

        user.github_access_token = access_token
        user.github_login = github_user['login']

        db.session.commit()

        login_user(user)

        return redirect(next_url or url_for('index'))


    # `next` is where to go after logging in, e.g. the page a visitor was browsing on herniarchiv.cz
    @app.route('/login/github')
    def login():
        next_url = safe_next_path(request.args.get('next'), request.host)
        if current_user.is_authenticated:
            return redirect(next_url or url_for('index'))

        # Kept in the session rather than GitHub's redirect_uri
        session.pop('login_next', None)
        if next_url:
            session['login_next'] = next_url

        return github.authorize()


    @app.route('/logout')
    def logout():
        logout_user()
        return redirect(url_for('index'))


    @app.route('/user')
    def user():
        return jsonify(github.get('/user'))


    @app.route('/')
    def index():
        return redirect(url_for('admin.index'))
    
    
    @app.route('/files/<int:file_id>/thumb', defaults={'thumb': True})
    @app.route('/files/<int:file_id>/thumb_<filename>', defaults={'thumb': True})
    @app.route('/files/<int:file_id>', defaults={'thumb': False})
    @app.route('/files/<int:file_id>/<filename>', defaults={'thumb': False})
    def file(file_id: int, filename: typing.Optional[str] = None, thumb: bool = False) -> Response:
        if filename:
            assert not filename.startswith('thumb_')
        file: typing.Optional[File] = File.query.get(file_id)
        if not file:
            abort(404)
        
        if not visible_to_current_user(file):
            return abort(403)

        # md5 rather than sha256 because rotating only recalculates md5
        etag: str | bool = file.md5.hex() if file.md5 else True

        if thumb:
            if not file.has_thumbnail:
                abort(404)
            if file.md5:
                etag = f'{etag}-thumb'
            try:
                return send_stored_file(file, file.filepath_thumbnail, file.full_filepath_thumbnail, etag)
            except FileStoreUnavailable:
                # A placeholder, so that pages full of thumbnails don't look broken
                response = send_from_directory(app.static_folder, 'img/thumbnail_unavailable.svg',
                                               conditional=False, etag=False, last_modified=None)
                response.status_code = 503
                response.retry_after = int(store_health.store_health().retry_after)
                response.headers['Cache-Control'] = 'no-store'
                return response
        return send_stored_file(file, file.filepath, file.full_filepath, etag)
        
    @app.route('/admin/<path:path>')
    def admin_redirect(path: str):
        # URLs in 2019-2024 started with admin, in 2024 this was public.
        print(request.url.split('/', 5)[-1])
        rest = request.url[len(request.url_root):].removeprefix('admin/')
        return redirect(f'{request.script_root}/{rest}', code=308)

    @app.route('/divide-by-zero')
    def divide_by_zero():
        return 1 / 0

    return app
