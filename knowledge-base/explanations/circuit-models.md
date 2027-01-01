# 低压板卡的电路模型

## 电路与测量

- KCL 用符号约定检查节点电流和，包括仪表和寄生支路。KVL 检查路径各段电压与参考端。对线性电阻用欧姆定律计算压降；若实际负载回流经过连接器、线缆或地线，测量参考的选择会改变观察结果。阻值和功率适用于对应的电流、温度和频率。 [基尔霍夫定律](https://openstax.org/books/university-physics-volume-2/pages/10-3-kirchhoffs-rules) · [电功率](https://openstax.org/books/university-physics-volume-2/pages/9-5-electrical-energy-and-power)
- 在板电阻和通断测量先确认断电和储能安全。其他并联支路、保护二极管、测量极性和电容充电会改变读数。分压计算应纳入持续负载和测量输入阻抗。ADC 的开关采样输入需要核对采集时间、源阻抗和参考稳定性。 [串并联电阻](https://openstax.org/books/university-physics-volume-2/pages/10-2-resistors-in-series-and-parallel) · [SAR ADC 输入建立](https://www.ti.com/lit/an/sbaa256b/sbaa256b.pdf)
- 一阶 RC 的时间常数用有效电阻和电容量。直流偏压、温度、ESR、探头与电路负载可以改变响应。电源纹波和信号边沿需要在已确认参考端、频带和仪器加载条件下评估。电平兼容需同时核对驱动端保证的输出、接收端阈值、参考一致性和负载。 [RC 电路](https://openstax.org/books/university-physics-volume-2/pages/10-5-rc-circuits) · [I²C 电气及时序](https://www.nxp.com/docs/en/user-guide/UM10204.pdf)
- 电阻可用直流电流或适当工况下的 RMS 电流估算功耗。器件能否承受还需核对脉冲额定值、环境温度、散热路径和降额。稳压级的余量、负载与保护模式取实际器件手册。 [电功率](https://openstax.org/books/university-physics-volume-2/pages/9-5-electrical-energy-and-power) · [LDO 压差](https://www.ti.com/lit/ta/ssztac2/ssztac2.pdf)

## 运放和比较器

先核对供电轨和参考源。正、负输入近似等电位发生在合适负反馈及线性工作条件下。实际数据手册同时约束共模范围、差分输入、温度、负载下摆幅及输出能力。失调和偏置电流会产生误差。单主极点条件下，可用噪声增益与 GBW 估算小信号带宽，压摆率和容性负载另行校验。 [运放规格](https://www.ti.com/lit/an/sloa011b/sloa011b.pdf)

| 拓扑 | 核对连接与工作区 | 主要歧义 |
| --- | --- | --- |
| 同相 | 信号接 + 端。− 端接 Rf/Rg 分压节点，Rg 到 Vref。 | 参考漂移、共模限制、负载削顶和反馈失效均可改变预期增益。 |
| 反相 | + 端接 Vref。输入经 Rin 接 − 求和点，Rf 到输出。 | 电流源直接注入应改用跨阻模型；参考源内阻和输入限幅需检查。 |
| 跟随 | 输出直接回 − 端，+ 端接信号，器件满足单位增益稳定条件。 | 探头或容性负载可能改变环路稳定性。 |
| 跨阻 | 约定电流正方向流入反相求和点，+ 端为 Vref。 | Rf 给出 DC 跨阻；Cf、输入寄生、传感器、布局和 Ib 另决定频响及误差。先核对高阻节点的可探测性。 |
| 差分 | 四电阻减法器，两侧比值匹配。 | 电阻比失配恶化共模抑制；校验折算到运放输入脚的共模及输出区间。 |
| 比较器 | 反相输入接信号，+ 端由参考与输出正反馈形成迟滞。 | 开漏输出的实际上拉和负载改变高电平。按两个输出状态各算阈值。 |

各拓扑的原始例图和边界条件见 [同相](https://www.ti.com/lit/an/sboa271a/sboa271a.pdf)、[反相](https://www.ti.com/tool/CIRCUIT060020)、[跟随](https://www.ti.com/lit/an/sboa092b/sboa092b.pdf#page=50)、[跨阻](https://www.ti.com/lit/an/sboa220b/sboa220b.pdf)、[差分](https://www.ti.com/lit/ab/sboa347a/sboa347a.pdf)及 [比较器](https://www.ti.com/lit/an/sboa219b/sboa219b.pdf)。

## 注册计算器

输入量使用 `{ "value": 数值或 null, "unit": 单位, "tolerance_percent": 百分数或 null }`。0 表示调用方明确视为精确输入，省略百分数表示容差未知。电压支持 V/mV/uV，电流支持 A/mA/uA/nA，电阻支持 ohm/kohm/Mohm，电容支持 F/uF/nF/pF，电阻比使用 `1`。

| calculator_id | 输入 | 理想关系 |
| --- | --- | --- |
| `ohm_voltage` | `i,r` | `V = I·R` |
| `resistor_power` | `i,r` | `P = I²R` |
| `loaded_divider` | `vin,r_top,r_bottom,vref`，可选 `r_load` | `Vref + (Vin−Vref)·Rlower/(Rtop+Rlower)`，下臂与接到 Vref 的负载并联。 |
| `rc_lowpass` | `r,c` | `τ = RC`，`fc = 1/(2πRC)` |
| `noninv_gain_with_reference` | `vin,vref,rf,rg` | `Vref + (1+Rf/Rg)(Vin−Vref)` |
| `inverting_gain_with_reference` | `vin,vref,rf,rin` | `Vref − (Rf/Rin)(Vin−Vref)` |
| `voltage_follower` | `vin` | `Vout ≈ Vin` |
| `transimpedance_dc` | `iin,vref,rf` | `Vref − Iin·Rf`。允许带符号电流。 |
| `matched_difference` | `vplus,vminus,vref,ratio` | `Vref + ratio·(Vplus−Vminus)`。容差应用于已匹配的共同电阻比；独立比值失配需另外分析。 |
| `comparator_inverting_thresholds` | `vref,vout_low,vout_high,r_ref,r_feedback` | 对两个输出状态计算 `(Rfeedback·Vref + Rref·Vout)/(Rref+Rfeedback)`。低态对应下降阈值，高态对应上升阈值。 |

- 线性运放的 `conditions` 可传 `negative_feedback`、`supply_valid`、`differential_input_valid`、`load_valid`、`dynamic_limits_valid`。跟随器另传 `unity_gain_stable`，跨阻另传 `dc_steady_state` 与 `current_into_summing_node`，差分另传 `ratios_matched`。只把已经核实的条件设为 true。
- 可按核实的手册条件提交 `common_mode_window`、`output_window`。两者分别使用 `min_v`、`max_v`，单位 V。任何已声明条件失败，或计算区间超出已提供的边界时，`applicability` 为 `outside_model`。必要条件或容差未知时保持 `unknown`。返回的理想值用于对照，无饱和状态的实测含义。
- 基础模型可声明 `ohmic_element`、`dc_or_rms_current`、`stiff_source_reference`、`load_model_confirmed`、`unloaded`、`single_pole`、`effective_r_and_c`，具体取决于计算器。比较器使用 `positive_feedback`、`supply_valid`、`valid_output_levels`、`input_range_valid`、`stiff_reference` 和 `output_configuration_valid`。
- 区间按输入给定的相对容差传播，覆盖固定模型的端点组合。容差未给齐时，区间字段为 null。缺必要数值时返回 `missing_input` 和空结果。运放或比较器的供电条件未知时也返回 `missing_input`，数学参数齐备时同时保留理想值。单位错配、非正电阻或电容及数值越界返回 `invalid_input`。计算值与实测证据分别归档。
