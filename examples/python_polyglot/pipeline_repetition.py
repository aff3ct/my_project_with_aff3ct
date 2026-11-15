#!/usr/bin/env python3
"""Polyglot Repetition Code Pipeline / Sequence Benchmark (Python Control Plane + C++ / Julia / Python Data Plane).

Assembles the exact Repetition Code digital communication chain of `examples/pipeline_julia/`
entirely from Python using `pyStreamPU` (`streampu`) and `py_aff3ct`, and supports:
  - C++ AFF3CT decoders: `--dec-implem FAST` (SIMD MIPP) or `--dec-implem STD` (scalar)
  - Julia Stateless_Julia decoders: `--dec-jl-ver v0|v1|v2|v3|v4` (from `../pipeline_julia/src/rep_decoder.jl`)
  - Python Stateful_core decoders: `--dec-implem PY_NUMPY` or `--dec-implem PY_NUMBA`
"""

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BUILD_DIR = os.path.join(HERE, "build")
if os.path.isdir(BUILD_DIR) and BUILD_DIR not in sys.path:
    sys.path.insert(0, BUILD_DIR)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import streampu as spu
import py_aff3ct
from tasks.rep_decoder import DecoderRepetitionPython


def build_decoder_rep_julia(
    K: int,
    N_cw: int,
    n_frames: int,
    buffered: bool,
    jl_ver: str,
    jl_filepath: str,
    force_jl_safe: bool,
) -> spu.Stateless_Julia:
    if not spu.julia.available():
        raise RuntimeError("pyStreamPU was not compiled with Julia support (-DSPU_LINK_JULIA=ON).")

    if jl_ver == "v0":
        fn_prefix, jl_safe, single_wave = "decode_rep_v0", True, False
    elif jl_ver == "v1":
        fn_prefix, jl_safe, single_wave = "decode_rep_v1", True, False
    elif jl_ver == "v2":
        fn_prefix, jl_safe, single_wave = "decode_rep_v2", True, False
    elif jl_ver == "v3":
        fn_prefix, jl_safe, single_wave = "decode_rep_v2", False, False
    elif jl_ver == "v4":
        fn_prefix, jl_safe, single_wave = "decode_rep_v4", force_jl_safe, True
    else:
        raise ValueError(f"Unknown Julia repetition decoder version: {jl_ver}")

    fn_name = fn_prefix + ("_buf" if buffered else "_nobuf")
    dec = spu.Stateless_Julia(jl_safe=jl_safe)
    dec.name = f"Decoder_repetition_JL_{jl_ver}"
    if single_wave:
        py_aff3ct.set_single_wave(dec, True)
    dec.n_frames = n_frames

    t = dec.create_task("decode_siho")
    t.replicable = True
    dec.create_socket_in(t, "Y_N", N_cw, spu.float32)
    dec.create_socket_out(t, "V_K", K, spu.int32)
    dec.create_codelet_file(t, jl_filepath, fn_name)
    dec.eval()
    return dec


def parse_args():
    default_jl_path = os.path.normpath(os.path.join(HERE, "..", "pipeline_julia", "src", "rep_decoder.jl"))
    p = argparse.ArgumentParser(description="Polyglot Repetition Code Pipeline / Sequence Benchmark (pyStreamPU)")
    p.add_argument("-K", "--info-bits", type=int, default=128, help="Information bits K (default: 128)")
    p.add_argument("-N", "--cw-size", type=int, default=512, help="Codeword size N (default: 512)")
    p.add_argument("-F", "--inter-fra", type=int, default=1, help="Inter-frame level F (default: 1)")
    p.add_argument("-t", "--threads", type=int, default=os.cpu_count() or 1, help="Number of worker threads")
    p.add_argument("-m", "--ebn0-min", type=float, default=0.0, help="Min Eb/N0 in dB")
    p.add_argument("-M", "--ebn0-max", type=float, default=6.0, help="Max Eb/N0 in dB")
    p.add_argument("-s", "--ebn0-step", type=float, default=1.0, help="Eb/N0 step in dB")
    p.add_argument("-e", "--max-fe", type=int, default=100, help="Max frame errors per SNR point")
    p.add_argument("--mnt-max-fra", type=int, default=0, help="Max analyzed frames per SNR point (0 = unlimited)")
    p.add_argument(
        "--dec-implem",
        type=str,
        default="FAST",
        choices=[
            "FAST",
            "STD",
            "JL_V0",
            "JL_V1",
            "JL_V2",
            "JL_V3",
            "JL_V4",
            "PY_V0",
            "PY_V1",
            "PY_V2",
            "PY_V3",
            "PY_V4",
            "PY_V3_PYCALL",
            "PY_NUMPY",
            "PY_NUMPY_SW",
            "PY_NUMBA",
            "PY_NUMBA_SW",
        ],
        help="Decoder implementation",
    )
    p.add_argument("--dec-jl", action="store_true", help="Use Julia Stateless_Julia repetition decoder")
    p.add_argument("--dec-jl-ver", type=str, default=None, choices=["v0", "v1", "v2", "v3", "v4"], help="Julia decoder tier")
    p.add_argument("--dec-py-ver", type=str, default=None, choices=["v0", "v1", "v2", "v3", "v4"], help="Python/Numba decoder tier")
    p.add_argument("--dec-jl-safe", action="store_true", help="Force jl_safe=True on v4")
    p.add_argument("--dec-jl-path", type=str, default=default_jl_path, help="Path to rep_decoder.jl")
    p.add_argument("--enc-no-buff", action="store_true", help="Disable buffered encoding")
    p.add_argument("--sim-sequence", action="store_true", help="Run a replicated Sequence instead of 3-stage Pipeline")
    p.add_argument("--sim-interstage-buf", type=int, default=0, help="Pipeline inter-stage buffer size")
    p.add_argument("--sim-active-waiting", action="store_true", help="Enable active waiting on inter-stage buffers")
    p.add_argument("--mixed", action="store_true",
                   help="Mixed-language stage 1: Python/Numba BPSK demodulator followed by the decoder (instead of the C++ demodulator in stage 0)")
    p.add_argument("--stage-split", type=str, default="source", choices=["source", "frontend", "rx"],
                   help="Pipeline split: source = [source | enc..dec | monitor]; frontend = [source..channel | "
                        "demod..dec | monitor]; rx = receiver-only chain [antenna replay | demod..dec | monitor]: "
                        "the noisy frames are generated once by the transmitter and replayed from a ring buffer")
    p.add_argument("--rx-buffer-mib", type=float, default=64.0,
                   help="Size of the replayed channel-sample ring buffer for --stage-split rx (MiB, > last-level cache)")
    p.add_argument("--sim-pin-threads", action="store_true", help="Pin pipeline/sequence threads to physical CPU cores via hwloc")
    p.add_argument("--sim-pin-offset", type=int, default=int(os.environ.get("SPU_PIN_OFFSET", "0")),
                   help="First hwloc PU used for pinning (e.g. 8 on Zen 4 / 4 on Orin AGX with isolcpus; env SPU_PIN_OFFSET)")
    p.add_argument("--sim-warmup", type=int, default=0, help="Number of warmup frames before timed execution")
    p.add_argument("--sim-rt-stats", action="store_true", help="Run a 2nd pass with hardware cycle-counter RT latency/jitter stats")
    p.add_argument("--sim-rt-skip", type=int, default=64, help="Number of initial waves to skip in RT stats pass")
    p.add_argument("--sim-rt-load", type=str, default="1",
                   help="Comma-separated source loads for the RT pass, as fractions of the throughput measured in the "
                        "1st pass (e.g. 1,0.9,0.5); 1 = saturated (unpaced), <1 = stage 0 paced like a sampled source")
    p.add_argument("--sim-stats", action="store_true", help="Enable per-task statistics")
    p.add_argument("-v", "--sim-verbose", action="store_true", help="Print # Exec_stats line per SNR")
    p.add_argument("--sim-dot", type=str, default="", help="Export Graphviz .dot file")
    return p.parse_args()


def main():
    args = parse_args()
    K, N_cw = args.info_bits, args.cw_size
    n_frames = args.inter_fra
    n_threads = max(1, args.threads)
    buffered = not args.enc_no_buff
    R = float(K) / float(N_cw)

    jl_dec = args.dec_jl
    jl_ver = args.dec_jl_ver or "v4"
    if args.dec_implem.startswith("JL_V"):
        jl_dec = True
        jl_ver = "v" + args.dec_implem[-1]

    # Instantiate C++ / Julia / Python modules
    source = py_aff3ct.Source_random_fast(K)
    encoder = py_aff3ct.Encoder_repetition_sys(K, N_cw, buffered)
    modem = py_aff3ct.Modem_BPSK_fast(N_cw)
    channel = py_aff3ct.Channel_AWGN_LLR(N_cw, "FAST")
    monitor = py_aff3ct.Monitor_BFER(K, args.max_fe, args.mnt_max_fra)
    sink = spu.sink_no(K, dtype=spu.int32)
    rx = args.stage_split == "rx"
    if rx:
        # receiver-only chain: the transmitter (source, encoder, modulator, channel) only fills the antenna buffer
        antenna = py_aff3ct.Antenna_replay(K, N_cw, int(args.rx_buffer_mib * (1 << 20)))
        modem_tx = py_aff3ct.Modem_BPSK_fast(N_cw)

    if jl_dec:
        spu.julia.init()
        decoder = build_decoder_rep_julia(K, N_cw, n_frames, buffered, jl_ver, args.dec_jl_path, args.dec_jl_safe)
        dec_desc = f"Julia Stateless_Julia ({jl_ver})"
    elif args.dec_implem == "FAST":
        decoder = py_aff3ct.Decoder_repetition_fast(K, N_cw, buffered)
        dec_desc = "C++ AFF3CT (FAST SIMD)"
    elif args.dec_implem == "STD":
        decoder = py_aff3ct.Decoder_repetition_std(K, N_cw, buffered)
        dec_desc = "C++ AFF3CT (STD scalar)"
    elif args.dec_implem in ("PY_NUMPY", "PY_NUMPY_SW"):
        decoder = DecoderRepetitionPython(K, N_cw, buffered, use_numba=False, single_wave=(args.dec_implem == "PY_NUMPY_SW"))
        dec_desc = f"Python Stateful_core ({args.dec_implem})"
    elif args.dec_implem == "PY_V3_PYCALL":
        # baseline: the Numba v3 kernel called from an interpreted Python codelet (pybind11, GIL held)
        decoder = DecoderRepetitionPython(K, N_cw, buffered, use_numba=True, py_ver="v3", python_call=True)
        dec_desc = "Python Stateful_core (Numba v3 via Python call)"
    elif args.dec_implem in ("PY_V0", "PY_V1", "PY_V2", "PY_V3", "PY_V4") or args.dec_py_ver is not None:
        py_ver = args.dec_py_ver or ("v" + args.dec_implem[-1])
        decoder = DecoderRepetitionPython(K, N_cw, buffered, use_numba=True, py_ver=py_ver)
        dec_desc = f"Python Stateful_core (Numba {py_ver})"
    elif args.dec_implem in ("PY_NUMBA", "PY_NUMBA_SW"):
        py_ver = "v3" if args.dec_implem == "PY_NUMBA_SW" else "v2"
        decoder = DecoderRepetitionPython(K, N_cw, buffered, use_numba=True, py_ver=py_ver)
        dec_desc = f"Python Stateful_core ({args.dec_implem} / Numba {py_ver})"
    else:
        raise ValueError(f"Unsupported decoder implementation: {args.dec_implem}")

    demod = None
    if args.mixed:
        from tasks.demod_numba import build_demod_bpsk_numba

        demod = build_demod_bpsk_numba(N_cw)
        dec_desc = "Python/Numba demodulator + " + dec_desc

    for mdl in (source, encoder, modem, channel, decoder, monitor, sink) + ((demod,) if demod is not None else ()):
        mdl.n_frames = n_frames
    if rx:
        for mdl in (antenna, modem_tx):
            mdl.n_frames = n_frames

    # Control Plane (Python). The noise level is read by the channel and the demodulator from a shared buffer.
    sigma_buf = py_aff3ct.Sigma_buffer(n_frames, 1.0)
    dem = modem if demod is None else demod

    # Sub-chains, called inside `spu.bind_only()` or the `spu.pipeline()` / `spu.sequence()` blocks below: there,
    # calling a task only binds its input sockets and returns its output sockets (nothing is executed).
    def transmit(u, mod=modem):
        """encoder -> modulator -> AWGN channel."""
        sigma_buf.bind(channel.add_noise["CP"])
        return channel.add_noise(X_N=mod.modulate(X_N1=encoder.encode(U_K=u)))

    def receive(y):
        """demodulator -> decoder, returns the decoded bits V_K."""
        sigma_buf.bind(dem.demodulate["CP"])
        decoder.decode_siho(Y_N=dem.demodulate(Y_N1=y))
        return decoder.decode_siho["V_K"]  # by name: the C++ decoders also output CWD

    if rx:
        # transmitter -> antenna.record: described here, executed by antenna.fill() (outside the pipeline)
        with spu.bind_only():
            u, _ = source.generate()
            antenna.record(U_K=u, Y_N=transmit(u, modem_tx))
        tx_tasks = [source.generate, encoder.encode, modem_tx.modulate, channel.add_noise]

    eff_buf = args.sim_interstage_buf if args.sim_interstage_buf > 0 else max(4, 2 * n_threads)

    print("#----------------------------------------------------------")
    print("# Polyglot Repetition Chain (Assembled in Python via pyStreamPU)")
    print(f"# Runtime        : {'Sequence (replicated)' if args.sim_sequence else 'Pipeline (3 stages)'}")
    print(f"# Threads (t)    : {n_threads}")
    print(f"# Stage split    : {args.stage_split}")
    print(f"# Inter-frame (F): {n_frames}")
    print(f"# Code (N, K)    : ({N_cw}, {K}), R = {R:.4f}")
    print(f"# Decoder backend: {dec_desc}")
    print("#----------------------------------------------------------")

    if rx and args.sim_sequence:
        raise ValueError("--stage-split rx is a pipeline chain (not supported with --sim-sequence)")
    if args.sim_pin_threads:
        py_aff3ct.thread_pinning_init()

    pin, o = args.sim_pin_threads, args.sim_pin_offset
    if args.sim_sequence:
        # the whole chain replicated on n_threads threads
        policy = "; ".join(f"PU_{o + i}" for i in range(n_threads)) if pin else ""
        with spu.sequence(n_threads, thread_pinning=pin, sequence_pinning_policy=policy) as seq:
            u, count = source.generate()
            v = receive(transmit(u))
            monitor.check_errors(U=u, V=v)
            sink.send_count(in_data=v, in_count=count)
        runtime = seq.sequence
        cloned_monitors = runtime.get_cloned_modules(monitor)
        monitor_red = py_aff3ct.Monitor_BFER_reduction(cloned_monitors)
        monitor_red.set_reduce_frequency_ms(1)
        if args.sim_dot:
            runtime.export_dot(args.sim_dot)
    else:
        # 3 stages: [source (or replayed antenna) | replicated stage on n_threads | monitor], each thread pinned
        # to its own core when --sim-pin-threads (o, o+1..o+t, o+t+1)
        def stage(n, cores):
            return spu.stage(n_threads=n, thread_pinning=pin, puids=list(cores) if pin else None)

        with spu.pipeline(buffer_size=eff_buf, active_waiting=args.sim_active_waiting) as pipe:
            if rx:
                with stage(1, [o]):
                    u, y = antenna.receive()
                with stage(n_threads, range(o + 1, o + 1 + n_threads)):
                    v = receive(y)
                with stage(1, [o + 1 + n_threads]):
                    monitor.check_errors(U=u, V=v)
            else:
                with stage(1, [o]):
                    u, count = source.generate()
                    if args.stage_split == "frontend":
                        y = transmit(u)
                with stage(n_threads, range(o + 1, o + 1 + n_threads)):
                    if args.stage_split == "source":
                        y = transmit(u)
                    v = receive(y)
                with stage(1, [o + 1 + n_threads]):
                    monitor.check_errors(U=u, V=v)
                    sink.send_count(in_data=v, in_count=count)
        runtime = pipe.pipeline
        monitor_red = None
        if args.sim_dot:
            runtime.export_dot(args.sim_dot)

    if args.sim_sequence:
        py_aff3ct.configure_sequence_tasks(runtime, args.sim_stats)
    else:
        py_aff3ct.configure_pipeline_tasks(runtime, args.sim_stats)

    def exec_pipe(max_fra):
        if rx:
            return py_aff3ct.exec_pipeline_rx(runtime, monitor, max_fra, n_frames)
        return py_aff3ct.exec_pipeline(runtime, monitor, source, max_fra, n_frames)

    def set_sigma(sig):
        sigma_buf.set_sigma(sig)
        if rx:  # regenerate the replayed frames at this noise level
            antenna.fill(tx_tasks)

    if rx:
        print(f"# Antenna buffer : {antenna.get_n_buf()} frames ({antenna.get_buffer_bytes() / 2**20:.1f} MiB of channel samples)")

    if args.sim_warmup > 0 and not args.sim_sequence:
        py_aff3ct.seed_pipeline_modules(runtime)
        esn0_w = py_aff3ct.ebn0_to_esn0(args.ebn0_min, R, 1)
        set_sigma(py_aff3ct.esn0_to_sigma(esn0_w, 1))
        runtime.set_rt_stats(False)
        exec_pipe(args.sim_warmup)
        py_aff3ct.reset_pipeline_modules(runtime)

    print("#  Eb/N0 |   Es/N0 |        FRA |         BE |         FE |        BER |        FER |  SIM_CTHR")
    print("#   (dB) |    (dB) |            |            |            |            |            |    (Mb/s)")

    ebn0 = args.ebn0_min
    while ebn0 <= args.ebn0_max + 1e-5:
        if args.sim_sequence:
            py_aff3ct.seed_sequence_modules(runtime)
        else:
            py_aff3ct.seed_pipeline_modules(runtime)
            runtime.set_rt_stats(False)

        esn0 = py_aff3ct.ebn0_to_esn0(ebn0, R, 1)
        sigma = py_aff3ct.esn0_to_sigma(esn0, 1)
        set_sigma(sigma)

        if args.sim_sequence:
            elapsed_us = py_aff3ct.exec_sequence(runtime, monitor_red)
            n_fra = monitor_red.get_n_analyzed_fra()
            n_be = monitor_red.get_n_be()
            n_fe = monitor_red.get_n_fe()
            ber = monitor_red.get_ber()
            fer = monitor_red.get_fer()
        else:
            elapsed_us = exec_pipe(args.mnt_max_fra)
            n_fra = monitor.get_n_analyzed_fra()
            n_be = monitor.get_n_be()
            n_fe = monitor.get_n_fe()
            ber = monitor.get_ber()
            fer = monitor.get_fer()

        info_thr_mbps = (float(n_fra) * float(K)) / elapsed_us if elapsed_us > 0.0 else 0.0
        coded_thr_mbps = (float(n_fra) * float(N_cw)) / elapsed_us if elapsed_us > 0.0 else 0.0

        print(
            f"  {ebn0:6.2f} |  {esn0:6.2f} | {n_fra:10d} | {n_be:10d} | {n_fe:10d} | "
            f"{ber:10.2e} | {fer:10.2e} | {info_thr_mbps:9.3f}"
        )

        if args.sim_verbose:
            print(
                f"# Exec_stats: ebn0={ebn0:.2f} fra={n_fra} elapsed_us={elapsed_us:.3f} "
                f"info_thr_mbps={info_thr_mbps:.6f} coded_thr_mbps={coded_thr_mbps:.6f}"
            )

        if args.sim_rt_stats and not args.sim_sequence:
            # stage-0 period at load L = (frames per wave) / (L x frame rate measured in the 1st pass)
            wave_ns = (float(n_frames) * elapsed_us * 1e3 / float(n_fra)) if n_fra > 0 else 0.0
            for load in [float(x) for x in args.sim_rt_load.split(",") if x.strip()]:
                pace_ns = wave_ns / load if (0.0 < load < 1.0) else 0.0
                py_aff3ct.reset_pipeline_modules(runtime)
                py_aff3ct.seed_pipeline_modules(runtime)
                runtime.reset_rt_stats()
                eff_rt_skip = min(args.sim_rt_skip, max(2, (n_fra // max(1, n_frames * n_threads)) // 4))
                runtime.set_rt_stats(True, eff_rt_skip)
                runtime.set_rt_pacing(pace_ns)
                exec_pipe(args.mnt_max_fra)
                rt = runtime.get_rt_stats()
                runtime.set_rt_stats(False)
                runtime.set_rt_pacing(0.0)
                stgs = rt["stages"]
                s0 = stgs[0] if len(stgs) > 0 else {}
                s1 = stgs[1] if len(stgs) > 1 else {}
                s2 = stgs[2] if len(stgs) > 2 else {}
                print(
                    f"# Rt_stats: ebn0={ebn0:.2f} load={load:.3f} pace_ns={pace_ns:.1f} e2e_calls={rt.get('e2e_n_calls', 0)} "
                    f"e2e_avg_ns={rt.get('e2e_avg_ns', 0.0):.2f} e2e_std_ns={rt.get('e2e_std_ns', 0.0):.2f} "
                    f"e2e_p10_ns={rt.get('e2e_p10_ns', 0.0):.2f} e2e_p25_ns={rt.get('e2e_p25_ns', 0.0):.2f} "
                    f"e2e_p50_ns={rt.get('e2e_p50_ns', 0.0):.2f} e2e_p75_ns={rt.get('e2e_p75_ns', 0.0):.2f} "
                    f"e2e_p90_ns={rt.get('e2e_p90_ns', 0.0):.2f} e2e_p99_ns={rt.get('e2e_p99_ns', 0.0):.2f} "
                    f"e2e_p999_ns={rt.get('e2e_p999_ns', 0.0):.2f} e2e_max_ns={rt.get('e2e_max_ns', 0.0):.2f} "
                    f"stg0_avg_ns={s0.get('avg_ns', 0.0):.2f} stg0_p50_ns={s0.get('p50_ns', 0.0):.2f} stg0_p99_ns={s0.get('p99_ns', 0.0):.2f} "
                    f"stg1_calls={s1.get('n_calls', 0)} stg1_avg_ns={s1.get('avg_ns', 0.0):.2f} stg1_std_ns={s1.get('std_ns', 0.0):.2f} "
                    f"stg1_p10_ns={s1.get('p10_ns', 0.0):.2f} stg1_p25_ns={s1.get('p25_ns', 0.0):.2f} "
                    f"stg1_p50_ns={s1.get('p50_ns', 0.0):.2f} stg1_p75_ns={s1.get('p75_ns', 0.0):.2f} "
                    f"stg1_p90_ns={s1.get('p90_ns', 0.0):.2f} stg1_p99_ns={s1.get('p99_ns', 0.0):.2f} "
                    f"stg1_p999_ns={s1.get('p999_ns', 0.0):.2f} stg1_max_ns={s1.get('max_ns', 0.0):.2f} "
                    f"stg2_avg_ns={s2.get('avg_ns', 0.0):.2f} stg2_p50_ns={s2.get('p50_ns', 0.0):.2f} stg2_p99_ns={s2.get('p99_ns', 0.0):.2f} "
                    # tails of the C++ stages (antenna, monitor): a Julia collection must not pause them (exp=gc)
                    f"stg0_p999_ns={s0.get('p999_ns', 0.0):.2f} stg0_max_ns={s0.get('max_ns', 0.0):.2f} "
                    f"stg2_p999_ns={s2.get('p999_ns', 0.0):.2f} stg2_max_ns={s2.get('max_ns', 0.0):.2f}"
                )

        if args.sim_sequence:
            monitor_red.reset()
            py_aff3ct.reset_sequence_modules(runtime)
        else:
            py_aff3ct.reset_pipeline_modules(runtime)

        ebn0 += args.ebn0_step

    if args.sim_stats:
        print("#")
        runtime.show_stats()

    print("#\n# End of the simulation")
    del monitor_red
    del runtime


if __name__ == "__main__":
    main()
