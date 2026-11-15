import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import qs.Common
import qs.Services
import qs.Modules.Plugins

// Runs ./gregg-watch (reads the keyboard, ~2 MB) and shows each brief it
// reports as a small pill in the top-right corner of the focused screen:
//     government → gv
// The pill never takes focus and lets clicks through, then fades away.
PluginComponent {
    id: root

    property string word: ""
    property string code: ""
    property string screenName: ""
    property bool showing: false
    property int crashes: 0

    readonly property int holdMs: 5000
    readonly property string helper: Qt.resolvedUrl("gregg-watch").toString().replace("file://", "")

    function show(line) {
        const parts = line.split("\t");
        if (parts.length !== 2)
            return;
        word = parts[0];
        code = parts[1];
        screenName = CompositorService.getFocusedScreenName() || "";
        showing = true;
        hideTimer.restart();
    }

    Process {
        id: watcher
        command: [root.helper]
        running: true
        stdout: SplitParser {
            onRead: data => root.show(data)
        }
        stderr: SplitParser {
            onRead: data => console.warn("greggHints:", data)
        }
        onExited: code => {
            // Restart after a crash or a keyd restart, but give up if it keeps failing.
            if (++root.crashes <= 5)
                restartTimer.start();
            else
                console.warn("greggHints: helper keeps exiting, stopped (code " + code + ")");
        }
    }

    Timer {
        id: restartTimer
        interval: 3000
        onTriggered: watcher.running = true
    }

    Timer {
        // Forgive old crashes so a long-running session can still recover.
        interval: 600000
        running: root.crashes > 0
        repeat: true
        onTriggered: root.crashes = 0
    }

    Timer {
        id: hideTimer
        interval: root.holdMs
        onTriggered: root.showing = false
    }

    PanelWindow {
        id: overlay

        screen: Quickshell.screens.find(s => s.name === root.screenName) ?? Quickshell.screens[0]
        visible: pill.opacity > 0
        color: "transparent"

        WlrLayershell.namespace: "dms:gregg-hints"
        WlrLayershell.layer: WlrLayer.Overlay
        // 0 = take no space, but stay clear of the bar's reserved area.
        WlrLayershell.exclusiveZone: 0
        WlrLayershell.keyboardFocus: WlrKeyboardFocus.None

        anchors {
            top: true
            right: true
        }
        margins {
            top: 16
            right: 16
        }

        implicitWidth: pill.width
        implicitHeight: pill.height

        // Empty input region: every click goes to the window underneath.
        mask: Region {}

        Rectangle {
            id: pill

            width: row.implicitWidth + Theme.spacingM * 2
            height: row.implicitHeight + Theme.spacingS * 2
            radius: height / 2
            color: Theme.surfaceContainerHigh
            border.width: 1
            border.color: Qt.alpha(Theme.outline, 0.35)

            opacity: root.showing ? 0.96 : 0
            Behavior on opacity {
                NumberAnimation {
                    duration: root.showing ? 120 : 260
                    easing.type: Easing.OutCubic
                }
            }

            Row {
                id: row
                anchors.centerIn: parent
                spacing: Theme.spacingS

                Text {
                    text: root.word
                    color: Theme.surfaceVariantText
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeMedium
                    anchors.verticalCenter: parent.verticalCenter
                }
                Text {
                    text: "→"
                    color: Qt.alpha(Theme.surfaceVariantText, 0.6)
                    font.family: Theme.fontFamily
                    font.pixelSize: Theme.fontSizeMedium
                    anchors.verticalCenter: parent.verticalCenter
                }
                Text {
                    text: root.code
                    color: Theme.primary
                    font.family: Theme.monoFontFamily
                    font.pixelSize: Theme.fontSizeMedium
                    font.weight: Font.DemiBold
                    anchors.verticalCenter: parent.verticalCenter
                }
            }
        }
    }
}
