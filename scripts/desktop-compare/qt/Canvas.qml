import QtQuick

Item {
    id: canvas
    width: 960
    height: 640
    required property bool upload
    required property bool stream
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
        fragmentShader: canvas.stream ? "qrc:/stream.frag.qsb" : "qrc:/canvas.frag.qsb"
    }
}
