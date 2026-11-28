# Cloud training

Use a rented NVIDIA GPU to train the 9B model. A training run on a small dataset takes about 30 to 90 minutes.

No file in this folder holds a key or an account. The base model repositories are public. You do not need a Hugging Face token.

## What you need

| Item | Value |
|---|---|
| GPU | NVIDIA with 24 GB VRAM (RTX 3090, RTX 4090, A5000, L4) |
| System RAM | 32 GB or more |
| Disk | 80 GB free |
| Image | A PyTorch image with CUDA 12.8 or newer, Ubuntu 22.04 or newer |
| Cost | About 0.3 to 0.8 USD per hour (check the price on the provider page) |

## Before you upload

1. Finish the data on your own computer. See `finetune/README.md`, section 2.
2. Validate it.

   ```sh
   uv run python -m finetune.convert validate finetune/data/train.jsonl finetune/data/eval.jsonl
   ```

3. Read the data again. Look for names, hosts, passwords and customer data.

**WARNING:** Your data leaves this computer. Upload only data that you may share.

4. Make the upload archive. It holds the code, the config and the data. It does not hold models or logs.

   ```sh
   tar czf sentinel-train.tgz config.yaml core tools memory agent/system_prompt.txt finetune/*.py finetune/__init__.py \
       finetune/cloud finetune/data/train.jsonl finetune/data/eval.jsonl
   ```

   If you want the cloud box to convert your notes, add `data/raw` to the archive.

## RunPod

1. Make an account on runpod.io. Add credit.
2. Choose **Pods**, then **Deploy**. Choose a 24 GB GPU (RTX 4090 or A5000).
3. Choose a PyTorch template. Set the container disk to 80 GB.
4. Start the pod. Open **Connect**. Use the web terminal or SSH.
5. Upload the archive. In Jupyter, use the upload button. With SSH, use `scp -P <port> sentinel-train.tgz root@<ip>:/workspace/`.
6. Go to the next section.

## Vast.ai

1. Make an account on vast.ai. Add credit.
2. In **Search**, filter: GPU RAM 24 GB or more, disk 80 GB or more, CUDA 12.8 or newer.
3. Rent an instance with a PyTorch image.
4. Connect with SSH or Jupyter. Upload the archive with `scp`.
5. Go to the next section.

## Google Colab

1. Open colab.research.google.com. Choose **Runtime**, **Change runtime type**, and a GPU with 24 GB or more (L4 or A100). The free T4 has 16 GB and is too small for the 9B model.
2. Upload the archive in the file panel.
3. In a cell, run:

   ```sh
   !tar xzf sentinel-train.tgz && bash finetune/cloud/run_cloud.sh
   ```

4. Colab stops idle sessions. Keep the tab open.

## Run

1. Open a terminal on the cloud box.
2. Unpack the archive.

   ```sh
   mkdir -p /workspace/sentinel && cd /workspace/sentinel
   tar xzf ../sentinel-train.tgz
   ```

3. Start the script.

   ```sh
   bash finetune/cloud/run_cloud.sh
   ```

   The script does five steps: install, convert, validate, train, export. It stops at the first error.

4. Wait. The log prints `step N/M  loss ...` for each training step. The loss must go down.

Useful options (set them before `bash`):

| Variable | Effect |
|---|---|
| `BASE_MODEL=Qwen/Qwen3.5-9B` | Use another base model. |
| `QUANT=Q8_0` | Use another GGUF quantization. |
| `SKIP_INSTALL=1` | Packages are already installed. |
| `SKIP_CONVERT=1` | Use `train.jsonl` and `eval.jsonl` as they are. |
| `TORCH_INDEX_URL=https://download.pytorch.org/whl/cu128` | Use a PyTorch wheel that matches the driver. |
| `TRAIN_CONFIG=finetune/cloud/lora-48gb.yaml` | LoRA in bf16, not QLoRA. Needs a 48 GB GPU (RTX A6000, A40, L40S). The script stops at the start if the GPU has less than 40 GB. |

LoRA example:

```sh
TRAIN_CONFIG=finetune/cloud/lora-48gb.yaml SKIP_CONVERT=1 bash finetune/cloud/run_cloud.sh
```

If the GPU runs out of memory, edit `config.yaml` on the cloud box: set `finetune.backends.cuda.max_seq_len` to 2048, or `batch_size` to 1 and `grad_accum` to 16.

## Download the result

1. Find the files.

   ```sh
   ls -lh finetune/outputs/cuda/gguf/
   ```

   You need the `.gguf` file (about 5.5 GB) and the `Modelfile`.

2. Download them. With SSH:

   ```sh
   scp -P <port> root@<ip>:/workspace/sentinel/finetune/outputs/cuda/gguf/'*' finetune/outputs/cuda/gguf/
   ```

3. Optional: also download `finetune/outputs/cuda/adapter/` (about 100 MB). You can use it to export again.
4. **Stop and delete the cloud instance.** The meter runs until you do.
5. Continue with `finetune/README.md`, section 4.
