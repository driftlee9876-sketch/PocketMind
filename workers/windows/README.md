# PocketMind Windows GPU Worker

## Prerequisites

- Windows 10/11
- Python 3.10+
- A local OpenAI-compatible inference server with a model already loaded (for example llama.cpp server or an Ollama OpenAI-compatible endpoint)
- Network access to your PocketMind coordinator

This worker does not install CUDA drivers or download models. Configure and verify your local GPU inference server first.

## Configure PowerShell

```powershell
$env:POCKETMIND_COORDINATOR_URL = "https://your-coordinator.example"
$env:POCKETMIND_ENROLLMENT_TOKEN = "the-enrollment-token-from-your-server"
$env:POCKETMIND_LOCAL_LLM_URL = "http://127.0.0.1:8080"
$env:POCKETMIND_LOCAL_LLM_MODEL = "your-loaded-model-alias"
$env:POCKETMIND_MODEL_IDS = "qwen3-4b,qwen2.5-coder-7b"
$env:POCKETMIND_LOCAL_MODEL_MAP_JSON = '{"qwen3-4b":"qwen3:4b","qwen2.5-coder-7b":"qwen2.5-coder:7b"}'
$env:POCKETMIND_BACKEND = "cuda"
$env:POCKETMIND_GPU_AVAILABLE = "true"
python .\worker.py
```

Set `POCKETMIND_MODEL_IDS` only to model IDs that are genuinely loaded/available on the local endpoint. For CPU inference set `POCKETMIND_GPU_AVAILABLE=false` and `POCKETMIND_BACKEND=llama.cpp`. The worker tries `nvidia-smi` to detect NVIDIA CUDA GPU memory automatically and advertises the largest individual NVIDIA GPU memory value (rather than summing multiple cards). For other GPU backends, explicitly set `POCKETMIND_GPU_AVAILABLE=true` and `POCKETMIND_BACKEND` only after verifying the local server actually uses that GPU. GPU detection defaults to `auto` and fails closed (CPU is advertised otherwise). GPU memory/RAM can be supplied using `POCKETMIND_GPU_MEMORY_MB` and `POCKETMIND_RAM_MB`. The optional `POCKETMIND_LOCAL_MODEL_MAP_JSON` maps each PocketMind model ID to the actual local server model name; use it when the server hosts more than one model. The Worker pauses when battery is below `POCKETMIND_MIN_BATTERY` (default 50%) and AC power is not connected. Metered-network detection defaults to false and can be explicitly configured with `POCKETMIND_UNMETERED`; thermal state can be supplied with `POCKETMIND_THERMAL_STATE` when reliable telemetry is available.

The worker enrolls once, saves a per-worker token under `%APPDATA%\PocketMind\worker.json`, sends heartbeats, claims compatible jobs, invokes the local `/v1/chat/completions` endpoint, validates non-empty output, and reports success/failure. Delete that file and re-enroll if you need to rotate its token.

Keep the model server bound to localhost. Do not expose the local inference server to the network. Put the coordinator behind HTTPS and keep enrollment/API tokens secret.

## PocketMind Wired

Extract the entire Windows Actions ZIP and open `PocketMind-Wired.exe`. Keep the bundled `runtime` directory beside it. This x64 Vulkan/RPC build is pinned to llama.cpp b13043 and checked against its release digest. On Windows select Android Platform Tools' `adb.exe` and a local GGUF. The app finds the bundled server automatically. It also detects platform-tools and apple-usb directories next to the EXE. Connect one Android device with a data cable and authorize USB debugging. The host only uses the chosen USB device and loopback services.

For PC-only inference, click **USB 연결 시작**. On Android choose **모델 선택 → 유선 GPU 연결**, then enter the eight-digit code displayed on Windows. It expires in five minutes and is single-use. **새 연결 코드** issues another code for the same running model. Close the host to release the model, credentials, and USB forwards.

For experimental layer splitting, first press **태블릿 GPU 제공 시작** on the Android device. Enter its separate eight-digit GPU code in **태블릿 GPU 제공 코드** on Windows. The bundled host is protocol-compatible with the pinned mobile build. A custom Windows build must also enable GPU and RPC and be compatible with revision `6606b17dd38199a6320ea788536ab14007ebe60c`. The bundled arm64 peer requires Vulkan, Android 9 or later, a visible app, USB debugging, and at least 20% battery. The app stops the peer on leaving the foreground, USB removal, or severe thermal status. No model download is required on the tablet. The launcher checks real layer offload and nonzero model buffers on each selected device before enabling chat. Performance depends on model size, drivers and cable speed.

The optional tunnel field accepts previously established private loopback RPC forwards. Each endpoint must belong to a trusted GPU peer. A passive cable cannot provide a network transport. The Android peer uses an abstract Unix socket restricted to the Android shell UID and does not listen on IP.

A foreground iPhone or iPad running a signed copy of the iOS build can also supply a Metal GPU to this Windows host. On that device open **모델 선택 → 유선 GPU 연결 → GPU 제공 시작**, use a physical USB cable, and trust the computer. Enter the Apple device code and select libusbmuxd's `iproxy.exe` on Windows. The Android device remains the chat screen. The iOS peer accepts only a one-time local pairing code followed by a per-session secret. It stops on leaving the foreground, low battery, or serious thermal pressure. The iOS Actions artifact is unsigned and requires the owner's Apple signing identity and provisioning before device installation.

### Qwen group inference over Wi-Fi

Use matching builds on the three devices. On the Galaxy Tab and iPhone, enable **이 기기의 Wi-Fi GPU 제공** and keep PocketMind in the foreground. In the Windows app open **Wi-Fi GPU 그룹 · PC에서 대화**, pair each device separately, then Ctrl-select both devices.

- **Qwen4 35B A3B Abliterated** — Download the 36.01 GB Q4_K_M GGUF with the button in the main Windows window before opening the group. Choose **모델 시작 / 중지** to load it. Windows checks the selected GPUs for actual model buffers before enabling chat. Model memory, context buffers and transfer time depend on the devices.
- **Qwen-Image 2.1 Uncensored Omni** — Stop the chat model, select the two donors and press **선택한 GPU로 Qwen 이미지 생성**. Download the model bundle on the PC once. It includes the denoiser, text encoder and VAE (12.82 GB). In a three-device session the PC denoises, the first listed selected donor encodes the prompt and the second decodes the image. The model card specifies the Qwen research license for non-commercial research and evaluation.

### Windows host with mobile controllers

Open the GPU group on the main Windows PC. Pair the participating PCs, iPhones and tablets, select the donors, then enable **모바일 원격 제어 켜기**. A machine used only as a controller can stay out of the GPU selection. For access from another network, check **다른 네트워크 허용** before enabling control and use **주 PC 초대 복사**. Import the invite on the mobile Wi-Fi GPU screen and pair that mobile device directly with the host.

On mobile open **Windows 주 PC 원격 제어**, select the paired host, and submit downloads, chat or image generation. The host can take six donors for a seven-device group. The first two image donors run the text encoder and VAE. Additional donors share diffusion layers with Windows. Keep donor apps in the foreground during computation.

Remote downloads, job history and PNG files live under the host user's local PocketMind folder. The queue accepts commands from multiple controllers and runs them in order. Disconnecting a controller leaves its jobs on the PC. Every controller can inspect and cancel shared jobs. A Windows restart marks the interrupted job and retains queued jobs. Reopen the host window and enable remote control to resume. USB inference and local phone chats remain available.
