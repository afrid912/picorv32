set_units -time ns 
create_clock -name clk -period 2.0 [get_ports clk]
set_input_delay 0.2 -clocks clk [all_inputs]
