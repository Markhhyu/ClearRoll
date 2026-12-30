cmake_minimum_required(VERSION 3.21)
project(CRBenchQt LANGUAGES CXX)

find_package(Qt6 6.8 REQUIRED COMPONENTS Quick ShaderTools)
add_executable(CRBench-qt main.cpp)
target_compile_features(CRBench-qt PRIVATE cxx_std_20)
target_link_libraries(CRBench-qt PRIVATE Qt6::Quick Qt6::GuiPrivate)
qt_add_resources(CRBench-qt canvas PREFIX "/" FILES Canvas.qml)
qt_add_shaders(CRBench-qt fragment PREFIX "/" NOGLSL NOHLSL NOMSL FILES canvas.frag stream.frag)
