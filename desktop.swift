import Cocoa
import WebKit

let interpreter = CommandLine.arguments[1]
let project = URL(fileURLWithPath: CommandLine.arguments[2], isDirectory: true)
let assets = project.appendingPathComponent("static", isDirectory: true)
let page = assets.appendingPathComponent("index.html")

final class Workspace: NSObject, WKScriptMessageHandlerWithReply, WKNavigationDelegate, WKUIDelegate, NSApplicationDelegate {
    let queue = DispatchQueue(label: "research.local.requests")
    var window: NSWindow!
    func applicationDidFinishLaunching(_ notification: Notification) {
        let config = WKWebViewConfiguration()
        config.userContentController.addScriptMessageHandler(self, contentWorld: .page, name: "research")
        let view = WKWebView(frame: .zero, configuration: config)
        view.navigationDelegate = self
        view.uiDelegate = self
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1160, height: 780),
                          styleMask: [.titled, .resizable, .closable, .miniaturizable], backing: .buffered, defer: false)
        window.title = "砚台 · 本地研究台"
        window.contentView = view
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        view.loadFileURL(page, allowingReadAccessTo: assets)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        decisionHandler(action.request.url?.standardizedFileURL == page.standardizedFileURL ? .allow : .cancel)
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.runModal()
        completionHandler()
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage, replyHandler: @escaping (Any?, String?) -> Void) {
        guard message.frameInfo.isMainFrame, message.frameInfo.request.url?.standardizedFileURL == page.standardizedFileURL,
              let data = try? JSONSerialization.data(withJSONObject: message.body) else {
            replyHandler(nil, "无效的本地请求")
            return
        }
        queue.async {
            do {
                let task = Process()
                let input = Pipe(), output = Pipe(), errors = Pipe()
                task.executableURL = URL(fileURLWithPath: interpreter)
                task.arguments = ["-E", project.appendingPathComponent("desktop_api.py").path]
                task.standardInput = input
                task.standardOutput = output
                task.standardError = errors
                try task.run()
                input.fileHandleForWriting.write(data)
                input.fileHandleForWriting.closeFile()
                let result = output.fileHandleForReading.readDataToEndOfFile()
                task.waitUntilExit()
                if task.terminationStatus != 0 {
                    let detail = String(data: errors.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8)
                    DispatchQueue.main.async { replyHandler(nil, detail ?? "本地请求失败") }
                } else {
                    let value = try JSONSerialization.jsonObject(with: result)
                    DispatchQueue.main.async { replyHandler(value, nil) }
                }
            } catch {
                DispatchQueue.main.async { replyHandler(nil, error.localizedDescription) }
            }
        }
    }
}
let app = NSApplication.shared
let workspace = Workspace()
app.setActivationPolicy(.regular)
app.delegate = workspace
app.run()
