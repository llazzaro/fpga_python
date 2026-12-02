#ifdef CPYTHON_CORE
#include "Vcpython_system.h"
using SystemTop = Vcpython_system;
#else
#include "Vfpga_system.h"
using SystemTop = Vfpga_system;
#endif
#include "verilated.h"
#include <cstdint>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <map>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

class Simulation {
public:
    SystemTop top;
    uint64_t cycles = 0;
    std::vector<unsigned> transmitted;
    bool held = false;
    unsigned held_data = 0;
    int ready_override = -1;

    void tick() {
        if (++cycles > 10000000) throw std::runtime_error("system cycle bound exceeded");
        top.clk = 0;
        top.tx_ready = ready_override < 0 ? cycles % 5 >= 2 : ready_override;
        top.eval();
        observe_tx();
        top.clk = 1; top.eval();
        top.clk = 0; top.eval();
    }

    void observe_tx() {
        if (top.reset) held = false;
        check_tx_stability();
        if (!top.reset && top.tx_valid && top.tx_ready) transmitted.push_back(top.tx_data);
        held = !top.reset && top.tx_valid && !top.tx_ready;
        held_data = top.tx_data;
    }

    void check_tx_stability() const {
        if (held && (!top.tx_valid || top.tx_data != held_data))
            throw std::runtime_error("serial TX changed under backpressure");
    }

    void reset() {
        top.rx_valid = 0; top.rx_error = 0;
        top.reset = 1; tick(); tick();
        top.reset = 0; tick();
    }

    void send(const std::string& hex) {
        if (hex.size() % 2) throw std::runtime_error("odd hexadecimal input length");
        for (size_t i = 0; i < hex.size(); i += 2) {
            top.rx_data = std::stoul(hex.substr(i, 2), nullptr, 16);
            top.rx_valid = 1; tick();
            top.rx_valid = 0; tick(); tick(); tick();
        }
    }
};

static void send_action(Simulation& simulation, std::istringstream& fields) {
    std::string hex;
    if (!(fields >> hex)) throw std::runtime_error("SEND requires hex data");
    simulation.send(hex);
}

static void wait_action(Simulation& simulation, std::istringstream& fields) {
    uint32_t count;
    if (!(fields >> count)) throw std::runtime_error("WAIT requires cycle count");
    for (uint32_t i = 0; i < count; ++i) simulation.tick();
}

static void ready_action(Simulation& simulation, std::istringstream& fields) {
    int ready;
    if (!(fields >> ready) || ready < -1 || ready > 1)
        throw std::runtime_error("READY requires -1, 0, or 1");
    simulation.ready_override = ready;
}

static void reset_action(Simulation& simulation, std::istringstream&) {
    simulation.reset();
}

static void error_action(Simulation& simulation, std::istringstream&) {
    simulation.top.rx_error = 1; simulation.tick();
    simulation.top.rx_error = 0; simulation.tick();
}

static void idle_action(Simulation& simulation, std::istringstream&) {
    if (simulation.top.busy)
        throw std::runtime_error("VM still busy while RESET acknowledgment is blocked");
}

static void execute_line(Simulation& simulation, const std::string& line) {
    using Action = void (*)(Simulation&, std::istringstream&);
    static const std::map<std::string, Action> actions = {
        {"SEND", send_action}, {"WAIT", wait_action}, {"READY", ready_action},
        {"RESET", reset_action}, {"ERROR", error_action}, {"ASSERT_IDLE", idle_action},
    };
    std::istringstream fields(line);
    std::string command;
    fields >> command;
    if (command.empty()) return;
    auto action = actions.find(command);
    if (action == actions.end()) throw std::runtime_error("unknown script command");
    action->second(simulation, fields);
}

static void report(const Simulation& simulation) {
    std::cout << "{\"tx_hex\":\"" << std::hex << std::setfill('0');
    for (auto byte : simulation.transmitted) std::cout << std::setw(2) << byte;
    std::cout << std::dec << "\",\"cycles\":" << simulation.cycles
              << ",\"busy\":" << unsigned(simulation.top.busy)
              << ",\"done\":" << unsigned(simulation.top.done)
              << ",\"status\":" << unsigned(simulation.top.status)
              << ",\"image_valid\":" << unsigned(simulation.top.image_valid) << "}\n";
}

int main(int argc, char** argv) {
    try {
        if (argc != 2) throw std::runtime_error("usage: system_sim ACTION_SCRIPT");
        std::ifstream script(argv[1]);
        if (!script) throw std::runtime_error("cannot open action script");
        Simulation simulation;
        simulation.reset();
        std::string line;
        while (std::getline(script, line)) execute_line(simulation, line);
        report(simulation);
        simulation.top.final();
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
