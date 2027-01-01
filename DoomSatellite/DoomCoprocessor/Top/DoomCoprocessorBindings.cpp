// ======================================================================
// \title  DoomCoprocessorBindings.cpp
// \brief Python bindings of the DoomCoprocessor topology state and lifecycle (fprime-python)
// ======================================================================
#include <csignal>
#include <string>

#include "DoomSatellite/DoomCoprocessor/Top/DoomCoprocessorTopology.hpp"
#include "DoomSatellite/DoomCoprocessor/Top/DoomCoprocessorTopologyDefs.hpp"
#include "FprimePython/FprimePython.hpp"

namespace {

//! The signals that stop the deployment. SIGHUP is what it gets when the terminal or SSH session it was started in
//! goes away
const int STOP_SIGNALS[] = {SIGINT, SIGTERM, SIGHUP, SIGQUIT};

//! Set by the first stop signal
volatile std::sig_atomic_t stopSignalled = 0;

//! Stop the topology on the first stop signal and take no action on later ones. Python signal handlers cannot run
//! while the interpreter thread is blocked in runTopology, and the default actions would end the process before the
//! held keys are released, so these stay in place from holdSignals to the end of the process. The stop request is
//! kept by the timer: a signal before runTopology makes it return at its first tick
void signalHandler(int signum) {
    if (stopSignalled == 0) {
        stopSignalled = 1;
        DoomCoprocessor::stopTopology();
    }
}

//! Handle the stop signals here for the rest of the process; each is blocked while the handler of another runs. A
//! signal that is ignored now stays ignored (nohup, a shell's background job). SIGKILL ends a stop that hangs
void holdSignals() {
    struct sigaction action = {};
    action.sa_handler = signalHandler;
    (void)sigemptyset(&action.sa_mask);
    for (const int signum : STOP_SIGNALS) {
        (void)sigaddset(&action.sa_mask, signum);
    }
    action.sa_flags = SA_RESTART;
    for (const int signum : STOP_SIGNALS) {
        struct sigaction current = {};
        if ((sigaction(signum, nullptr, &current) == 0) && (current.sa_handler != SIG_IGN)) {
            (void)sigaction(signum, &action, nullptr);
        }
    }
}

//! Run the topology until a signal stops it. The handlers are not given back: the keys are released and the topology
//! torn down after this returns, and a second signal must not end the process before that is done
void runTopologyUntilSignal() {
    holdSignals();
    DoomCoprocessor::runTopology();
}

}  // namespace

//! Bind the deployment into the fprime_py module (called by the fprime-python generated module initialization)
void setup_user_deployment(pybind11::module_& m) {
    // TopologyState holds a const char* (set from argv by the C++ main); the Python string is copied into
    // module-lifetime storage so Python need not keep it alive
    static std::string hubRemoteAddressStorage;
    pybind11::class_<DoomCoprocessor::TopologyState>(m, "TopologyState")
        .def(pybind11::init<>())
        .def_property(
            "hubRemoteAddress",
            [](const DoomCoprocessor::TopologyState& state) {
                return std::string((state.hubRemoteAddress != nullptr) ? state.hubRemoteAddress : "");
            },
            [](DoomCoprocessor::TopologyState& state, const std::string& value) {
                hubRemoteAddressStorage = value;
                state.hubRemoteAddress = hubRemoteAddressStorage.c_str();
            },
            "IPv4 address of the remote (control node) GenericHub deployment")
        .def_readwrite("hubRemotePort", &DoomCoprocessor::TopologyState::hubRemotePort,
                       "UDP port the remote GenericHub receives on")
        .def_readwrite("hubLocalPort", &DoomCoprocessor::TopologyState::hubLocalPort,
                       "UDP port this GenericHub receives on");

    // The project lifecycle (DoomCoprocessorTopology.cpp): configures the hub and the timer in addition to the
    // autocoded phases
    m.def("setup_topology", &DoomCoprocessor::setupTopology, pybind11::arg("state"),
          "Set up the DoomCoprocessor topology: autocoded phases, hub, and tasks");
    m.def("hold_signals", &holdSignals,
          "Handle SIGINT/SIGTERM/SIGHUP/SIGQUIT, unless ignored now, in the deployment to the end of the process: the "
          "first stops the topology (also when it comes before run_topology), later ones are ignored");
    m.def("run_topology", &runTopologyUntilSignal, pybind11::call_guard<pybind11::gil_scoped_release>(),
          "Drive the rate groups until a stop signal or stop_topology; releases the interpreter lock so Python "
          "components run on the F Prime threads");
    m.def("stop_topology", &DoomCoprocessor::stopTopology, pybind11::call_guard<pybind11::gil_scoped_release>(),
          "Stop the timer driving the rate groups, returning run_topology");
    m.def("teardown_topology", &DoomCoprocessor::teardownTopology, pybind11::arg("state"),
          "Stop the tasks and tear down the DoomCoprocessor topology");
}
