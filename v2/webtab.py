"""The Clavis tab's browser view: a second web view inside Othello's own window.

Most news sites refuse to be shown inside another page's frame, so the tab cannot be a frame in Othello's page. It is a
web view of its own, laid over the place the page keeps for it: Microsoft Edge's (WebView2) on Windows, WebKit's on a
Mac, and Qt's on Linux. The page tells the host where that place is (in its own pixels) and when the tab is hidden.

- Nothing in it can reach Othello: it has no bridge to Python, its own storage, and its own browser processes, so a web
  page that crashes takes down that page and not Othello's window.
- Nothing in it opens another browser. A link that asks for a new window opens in the same view. Addresses that are not
  web pages (mailto:, app links) are refused and reported.
- Outside links pressed in Othello's own window are sent here too: pywebview hands those to Python's `webbrowser`, and
  keep_links_inside() puts this tab in its place, for Othello's window only.

Every call may come from any thread; the work is done on the window system's own thread, and nothing here waits for it.
"""

from __future__ import annotations

import sys
import threading
import urllib.parse
from pathlib import Path
from typing import Callable

SAFE = ("http", "https")
INSIDE = SAFE + ("about", "blob", "data")     # what a page may load in itself


def web_address(url) -> bool:
    try:
        u = urllib.parse.urlsplit(str(url or ""))
        return u.scheme.lower() in SAFE and bool(u.hostname)
    except ValueError:
        return False


class WebTab:
    """What the host uses. Without a native view (Othello in a web browser, or a window system not known here),
    `native` is False and the Clavis tab shows a page's text instead."""

    def __init__(self, storage: Path, log: Callable[[str], None] | None = None):
        self.storage = Path(storage)
        self.log = log or (lambda m: None)
        self.window = None
        self.view = None
        self.problem: str | None = None
        self.used = False                        # something has been opened in it
        self.place_ = {"x": 0, "y": 0, "w": 0, "h": 0, "ratio": 1.0, "visible": False}
        self.state = {"url": "", "title": "", "loading": False, "back": False, "forward": False, "error": None}
        self._making = threading.Lock()

    @property
    def native(self) -> bool:
        return self.window is not None and self.problem is None and backend() is not None

    def attach(self, window) -> None:
        self.window = window

    def _run(self, fn: Callable) -> None:
        """Do fn(view) on the window system's thread, making the view first if there is none."""
        if not self.native:
            return
        def work():
            try:
                with self._making:
                    if self.view is None:
                        self.view = backend()(self)
                fn(self.view)
            except Exception as e:           # the tab may fail; Othello's window may not
                self.problem = f"{type(e).__name__}: {e}"
                self.log(f"the Clavis tab's browser view failed: {self.problem}")
        try:
            backend().on_window_thread(self.window, work)
        except Exception as e:
            self.problem = f"{type(e).__name__}: {e}"
            self.log(f"the Clavis tab's browser view could not be reached: {self.problem}")

    def place(self, x, y, w, h, ratio=1.0, visible=True) -> None:
        nums = [max(-20000.0, min(20000.0, float(v))) for v in (x, y, w, h)]
        self.place_ = {"x": nums[0], "y": nums[1], "w": max(0.0, nums[2]), "h": max(0.0, nums[3]),
                       "ratio": max(0.25, min(8.0, float(ratio or 1))), "visible": bool(visible)}
        if self.view is None and not visible:
            return                               # never opened: nothing to hide
        self._run(lambda v: v.place(self.place_))

    def navigate(self, url: str) -> None:
        if not web_address(url):
            raise ValueError("only web pages can be opened")
        self.used = True
        self.state.update(url=url, title="", loading=True, error=None)
        self._run(lambda v: v.load(url))

    def act(self, what: str) -> None:
        if what not in ("back", "forward", "reload", "stop"):
            raise ValueError("unknown action")
        if self.view is not None:
            self._run(lambda v: getattr(v, what)())

    def crashed(self, what: str = "This page stopped working.") -> None:
        self.state.update(loading=False, error=what + " Othello is not affected. Press Reload to open it again.")
        self.log("the Clavis tab: a page's own process ended")

    def refused(self, url: str) -> None:
        self.log("the Clavis tab did not open an address that is not a web page: " + str(url)[:80].split("?")[0])

    def screenshot_ready(self) -> bool:
        return self.view is not None


# ---------------------------------------------------------------- one class for each window system

class QtView:
    """Linux (and tests): a QWebEngineView laid over Othello's own."""

    @staticmethod
    def on_window_thread(window, work) -> None:
        from qtpy.QtCore import QObject, Qt, Signal

        class Call(QObject):
            go = Signal()

            def run(self):                   # a method, so Qt runs it on this object's thread: the window's
                try:
                    work()
                finally:
                    QtView._calls.discard(self)
        c = Call()
        c.moveToThread(window.native.thread())
        QtView._calls.add(c)                 # kept until it has run
        c.go.connect(c.run, Qt.ConnectionType.QueuedConnection)
        c.go.emit()
    _calls: set = set()

    def __init__(self, tab: WebTab):
        from qtpy.QtCore import QUrl
        from qtpy.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
        from qtpy.QtWebEngineWidgets import QWebEngineView
        self.QUrl, self.tab = QUrl, tab

        class Page(QWebEnginePage):
            def acceptNavigationRequest(self, url, kind, main):
                if url.scheme().lower() not in INSIDE:
                    tab.refused(url.toString())
                    return False
                return True
        parent = tab.window.native
        self.profile = QWebEngineProfile("clavis-tab", parent)
        self.profile.setPersistentStoragePath(str(tab.storage))
        self.v = QWebEngineView(parent)
        page = Page(self.profile, self.v)
        self.v.setPage(page)
        page.newWindowRequested.connect(lambda r: self.load(r.requestedUrl().toString()) if web_address(r.requestedUrl().toString()) else None)
        page.renderProcessTerminated.connect(lambda *_: tab.crashed())
        self.v.loadStarted.connect(lambda: (tab.state.update(loading=True, error=None), self._now()))
        self.v.loadFinished.connect(lambda ok: (tab.state.update(loading=False), self._now()))
        self.v.urlChanged.connect(lambda u: self._now())
        self.v.titleChanged.connect(lambda t: self._now())

    def _now(self) -> None:
        h = self.v.history()
        self.tab.state.update(url=self.v.url().toString() or self.tab.state["url"], title=self.v.title(), back=h.canGoBack(), forward=h.canGoForward())

    def place(self, p: dict) -> None:
        z = p["ratio"] / (self.v.devicePixelRatioF() or 1)
        self.v.setGeometry(round(p["x"] * z), round(p["y"] * z), round(p["w"] * z), round(p["h"] * z))
        self.v.setVisible(p["visible"])
        if p["visible"]:
            self.v.raise_()

    def load(self, url: str) -> None:
        self.v.load(self.QUrl(url))

    def back(self): self.v.back()
    def forward(self): self.v.forward()
    def reload(self): self.v.reload()
    def stop(self): self.v.stop()


class EdgeView:
    """Windows: a WebView2 control laid over Othello's own in the same form. Its own data folder gives it browser
    processes of its own, so if Edge fails in this view, Othello's page is not touched."""

    @staticmethod
    def on_window_thread(window, work) -> None:
        from System import Func, Type
        window.native.BeginInvoke(Func[Type](work))

    def __init__(self, tab: WebTab):
        from Microsoft.Web.WebView2.WinForms import CoreWebView2CreationProperties, WebView2
        from System.Drawing import Rectangle
        from System.Windows.Forms import DockStyle
        self.Rectangle, self.tab, self.wanted = Rectangle, tab, None
        self.form = tab.window.native
        self.v = WebView2()
        props = CoreWebView2CreationProperties()
        props.UserDataFolder = str(tab.storage)
        self.v.CreationProperties = props
        self.v.Dock = getattr(DockStyle, "None")
        self.v.Visible = False
        self.form.Controls.Add(self.v)
        self.v.CoreWebView2InitializationCompleted += self._ready
        self.v.NavigationStarting += self._starting
        self.v.NavigationCompleted += self._completed
        self.v.SourceChanged += lambda s, a: self._now()
        self.v.EnsureCoreWebView2Async(None)

    def _ready(self, sender, args) -> None:
        if not args.IsSuccess:
            self.tab.problem = "Microsoft Edge WebView2 did not start: " + str(args.InitializationException)[:200]
            self.tab.log("the Clavis tab: " + self.tab.problem)
            return
        core = self.v.CoreWebView2
        core.Settings.AreDevToolsEnabled = False
        core.Settings.IsPasswordAutosaveEnabled = False
        core.NewWindowRequested += self._new_window
        core.ProcessFailed += lambda s, a: self.tab.crashed()
        core.DocumentTitleChanged += lambda s, a: self._now()
        core.HistoryChanged += lambda s, a: self._now()
        try:
            core.LaunchingExternalUriScheme += self._outside
        except AttributeError:                      # an older WebView2: NavigationStarting still refuses them
            pass
        if self.wanted:
            url, self.wanted = self.wanted, None
            core.Navigate(url)

    def _new_window(self, sender, args) -> None:
        args.Handled = True
        url = str(args.Uri)
        if web_address(url):
            self.load(url)

    def _outside(self, sender, args) -> None:
        args.Cancel = True
        self.tab.refused(str(args.Uri))

    def _starting(self, sender, args) -> None:
        url = str(args.Uri)
        if urllib.parse.urlsplit(url).scheme.lower() not in INSIDE:
            args.Cancel = True
            self.tab.refused(url)
            return
        self.tab.state.update(loading=True, error=None)

    def _completed(self, sender, args) -> None:
        self.tab.state.update(loading=False)
        self._now()

    def _now(self) -> None:
        core = self.v.CoreWebView2
        if core is not None:
            now = str(core.Source)
            self.tab.state.update(url=now if now != "about:blank" else self.tab.state["url"], title=str(core.DocumentTitle), back=bool(core.CanGoBack),
                                  forward=bool(core.CanGoForward))

    def place(self, p: dict) -> None:
        r = p["ratio"]                               # Windows Forms counts the screen's own pixels
        self.v.Bounds = self.Rectangle(round(p["x"] * r), round(p["y"] * r), round(p["w"] * r), round(p["h"] * r))
        self.v.Visible = p["visible"]
        if p["visible"]:
            self.v.BringToFront()

    def load(self, url: str) -> None:
        if self.v.CoreWebView2 is None:
            self.wanted = url
        else:
            self.v.CoreWebView2.Navigate(url)

    def back(self): self.v.GoBack()
    def forward(self): self.v.GoForward()
    def reload(self): self.v.Reload()
    def stop(self): self.v.Stop()


class MacView:
    """A Mac: a WKWebView laid over Othello's own. Each page runs in WebKit's own processes, apart from Othello's."""
    _delegate_class = None

    @staticmethod
    def on_window_thread(window, work) -> None:
        from PyObjCTools import AppHelper
        AppHelper.callAfter(work)

    @classmethod
    def _delegate(cls):
        if cls._delegate_class is None:
            import Foundation
            import objc  # noqa: F401
            import WebKit

            class OthelloClavisTabDelegate(Foundation.NSObject):
                def webView_didStartProvisionalNavigation_(self, view, nav):
                    self.owner.tab.state.update(loading=True, error=None)
                    self.owner._now()

                def webView_didCommitNavigation_(self, view, nav):
                    self.owner._now()

                def webView_didFinishNavigation_(self, view, nav):
                    self.owner.tab.state.update(loading=False)
                    self.owner._now()

                def webView_didFailProvisionalNavigation_withError_(self, view, nav, error):
                    self.owner._failed(error)

                def webView_didFailNavigation_withError_(self, view, nav, error):
                    self.owner._failed(error)

                def webViewWebContentProcessDidTerminate_(self, view):
                    self.owner.tab.crashed()

                def webView_decidePolicyForNavigationAction_decisionHandler_(self, view, action, decide):
                    url = str(action.request().URL().absoluteString() or "")
                    if url and urllib.parse.urlsplit(url).scheme.lower() not in INSIDE:
                        self.owner.tab.refused(url)
                        decide(WebKit.WKNavigationActionPolicyCancel)
                    else:
                        decide(WebKit.WKNavigationActionPolicyAllow)

                def webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures_(self, view, config, action, features):
                    url = str(action.request().URL().absoluteString() or "")
                    if web_address(url):
                        view.loadRequest_(action.request())      # a new window opens in the same view
                    return None
            cls._delegate_class = OthelloClavisTabDelegate
        return cls._delegate_class

    def __init__(self, tab: WebTab):
        import AppKit
        import Foundation
        import WebKit
        self.AppKit, self.Foundation, self.tab = AppKit, Foundation, tab
        from webview.platforms.cocoa import BrowserView
        self.host = BrowserView.instances[tab.window.uid].webview
        config = WebKit.WKWebViewConfiguration.alloc().init()
        try:                                          # a store of its own (macOS 14 and later); otherwise the app's
            uid = Foundation.NSUUID.alloc().initWithUUIDString_("6E9C2B0A-5C7B-4E0B-9C1E-0C1A715A0002")
            config.setWebsiteDataStore_(WebKit.WKWebsiteDataStore.dataStoreForIdentifier_(uid))
        except AttributeError:
            pass
        self.v = WebKit.WKWebView.alloc().initWithFrame_configuration_(AppKit.NSMakeRect(0, 0, 10, 10), config)
        self.delegate = self._delegate().alloc().init()
        self.delegate.owner = self
        self.v.setNavigationDelegate_(self.delegate)
        self.v.setUIDelegate_(self.delegate)
        self.v.setAllowsBackForwardNavigationGestures_(True)
        self.v.setHidden_(True)
        self.host.addSubview_positioned_relativeTo_(self.v, AppKit.NSWindowAbove, None)

    def _now(self) -> None:
        url = self.v.URL()
        self.tab.state.update(url=str(url.absoluteString()) if url else self.tab.state["url"], title=str(self.v.title() or ""),
                              back=bool(self.v.canGoBack()), forward=bool(self.v.canGoForward()))

    def _failed(self, error) -> None:
        self.tab.state.update(loading=False)
        if error.code() not in (-999, 102):          # stopped by a newer page, or handed to a download
            self.tab.state["error"] = "This page could not be opened: " + str(error.localizedDescription())
        self._now()

    def place(self, p: dict) -> None:
        whole = self.host.bounds().size.height
        y = p["y"] if self.host.isFlipped() else whole - p["y"] - p["h"]
        self.v.setFrame_(self.AppKit.NSMakeRect(p["x"], y, p["w"], p["h"]))
        self.v.setHidden_(not p["visible"])

    def load(self, url: str) -> None:
        u = self.Foundation.NSURL.URLWithString_(url)
        if u is None:
            self.tab.state.update(loading=False, error="This address could not be read.")
            return
        self.v.loadRequest_(self.Foundation.NSURLRequest.requestWithURL_(u))

    def back(self): self.v.goBack()
    def forward(self): self.v.goForward()
    def reload(self): self.v.reload()
    def stop(self): self.v.stopLoading()


def backend():
    """The class for the window system pywebview is using, or None when there is none known here."""
    if sys.platform.startswith("win"):
        return EdgeView if "webview.platforms.edgechromium" in sys.modules else None
    if sys.platform == "darwin":
        return MacView
    return QtView if "webview.platforms.qt" in sys.modules else None


class _Inside:
    """Stands where pywebview keeps Python's `webbrowser`: an outside link in Othello's window goes to the Clavis tab."""

    def __init__(self, send: Callable[[str], None]):
        self._send = send

    def open(self, url, *_args, **_kw) -> bool:
        if web_address(url):
            self._send(str(url))
        return True

    open_new = open_new_tab = open


def keep_links_inside(send: Callable[[str], None]) -> list[str]:
    """Give every window system pywebview has loaded this tab instead of the computer's browser. Returns their names."""
    done = []
    for name in ("edgechromium", "winforms", "cocoa", "qt", "gtk", "mshtml", "cef"):
        mod = sys.modules.get("webview.platforms." + name)
        if mod is not None and hasattr(mod, "webbrowser"):
            mod.webbrowser = _Inside(send)
            done.append(name)
    return done
