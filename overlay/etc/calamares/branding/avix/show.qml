import QtQuick 2.0;
import calamares.slideshow 1.0;

Presentation
{
    id: presentation

    Timer {
        interval: 6000
        running: presentation.activatedInCalamares
        repeat: true
        onTriggered: presentation.goToNextSlide()
    }

    Slide {
        Image {
            id: logo1
            source: "logo.png"
            width: 180; height: 180
            fillMode: Image.PreserveAspectFit
            anchors.centerIn: parent
            anchors.verticalCenterOffset: -50
        }
        Text {
            anchors.horizontalCenter: logo1.horizontalCenter
            anchors.top: logo1.bottom
            anchors.topMargin: 24
            text: "AVIX OS устанавливается на ваш компьютер.<br/>Это займёт несколько минут."
            font.pixelSize: 18
            color: "#14183a"
            horizontalAlignment: Text.Center
            width: presentation.width
            wrapMode: Text.WordWrap
        }
    }

    Slide {
        centeredText: "Google Chrome поставится сам при первом подключении к интернету<br/>и дальше будет обновляться вместе с системой."
    }

    Slide {
        centeredText: "Раскладка клавиатуры переключается сочетанием Cmd + Пробел, как на macOS."
    }

    function onActivate() { presentation.currentSlide = 0; }
    function onLeave() { }
}
