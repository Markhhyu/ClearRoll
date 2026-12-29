import QtQuick

Item {
    id: canvas
    width: 960
    height: 640
    required property bool upload
    property int frameNumber: 0

    Image {
        id: pixels
        visible: false
        asynchronous: false
        cache: false
        smooth: false
        source: "image://bench/" + (canvas.upload ? canvas.frameNumber : 0)
    }

    ShaderEffect {
        anchors.fill: parent
        blending: false
        property var source: pixels
        property int n: canvas.frameNumber
        fragmentShader: "qrc:/canvas.frag.qsb"
    }
}
