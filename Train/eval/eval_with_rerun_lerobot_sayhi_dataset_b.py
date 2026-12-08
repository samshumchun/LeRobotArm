from pathlib import Path
import torch
import numpy as np
import mujoco
import mujoco.viewer
import time
from PIL import Image

from lerobot.policies.act.modeling_act import ACTPolicy
from lerobot.policies import make_pre_post_processors

def main():
    # 1. 設定裝置與模型/場景路徑
    device = torch.device("mps")
    checkpoint_path = Path("/Users/samshum/Library/Mobile Documents/com~apple~CloudDocs/VTC/IT114124/Semester4/ITE4116M/LeRobotArm/outputs/train/lerobot_sayhi_pose_b/shake/act/checkpoints/last/pretrained_model")
    scene_path = Path("/Users/samshum/Library/Mobile Documents/com~apple~CloudDocs/VTC/IT114124/Semester4/ITE4116M/LeRobotArm/SO-ARM100/Simulation/SO101/scene.xml")

    print(f"正在載入 ACT 模型: {checkpoint_path}")
    policy = ACTPolicy.from_pretrained(checkpoint_path)
    policy.to(device)
    policy.eval()

    preprocessor, postprocessor = make_pre_post_processors(
        policy_cfg=policy.config,
        pretrained_path=checkpoint_path,
        preprocessor_overrides={"device_processor": {"device": str(device)}},
    )

    print(f"正在載入 MuJoCo 場景: {scene_path}")
    model = mujoco.MjModel.from_xml_path(str(scene_path))
    data = mujoco.MjData(model)

    renderer = mujoco.Renderer(model, height=480, width=640)

    print("啟動 MuJoCo 互動視窗與循環揮手控制迴圈...")
    
    captured_img_saved = False
    initial_qpos = data.qpos[:model.nu].copy()

    with mujoco.viewer.launch_passive(model, data) as viewer:
        episode_step = 0
        max_episode_steps = 320  
        prev_ctrl = None

        while viewer.is_running():
            step_start = time.time()

            # 每一輪循環結束時，自動重置
            if episode_step >= max_episode_steps:
                print("--- 執行完一次揮手，重置狀態進入下一輪循環 ---")
                policy.reset()
                preprocessor.reset()
                postprocessor.reset()
                
                data.qpos[:model.nu] = initial_qpos
                mujoco.mj_forward(model, data)
                
                episode_step = 0
                prev_ctrl = None
                time.sleep(0.5)

            # 1. 抓取相機畫面
            try:
                renderer.update_scene(data, camera="front")
            except Exception:
                renderer.update_scene(data)

            img = renderer.render()

            if not captured_img_saved:
                Image.fromarray(img).save("mujoco_captured_view.png")
                print("【提示】已自動儲存當前相機視角畫面至 mujoco_captured_view.png")
                captured_img_saved = True

            img_tensor = torch.from_numpy(img).permute(2, 0, 1).float() / 255.0

            # 2. 取得當前狀態（使用弧度 rad）
            current_qpos_rad = data.qpos[:model.nu].astype(np.float32)
            state_tensor = torch.from_numpy(current_qpos_rad).float()

            batch = {
                "observation.images.front": img_tensor.unsqueeze(0).to(device),
                "observation.state": state_tensor.unsqueeze(0).to(device),
            }

            # 3. 模型推理
            with torch.no_grad():
                processed_batch = preprocessor(batch)
                action = policy.select_action(processed_batch)
                action = postprocessor(action)

            action_np = action.squeeze(0).cpu().numpy()
            if action_np.ndim > 1:
                action_np = action_np[0]

            # 4. 確保輸出是弧度且維度正確 (6-DOF)
            if np.max(np.abs(action_np)) > 3.5:
                target_ctrl = np.deg2rad(action_np)
            else:
                target_ctrl = action_np

            num_actuators = min(len(target_ctrl), model.nu)
            target_ctrl = target_ctrl[:num_actuators]

            # 5. 動作增益放大（以當前控制目標為基準放大變動量）
            action_gain = 1.30  
            if prev_ctrl is not None:
                target_ctrl = prev_ctrl + action_gain * (target_ctrl - prev_ctrl)

            # 6. 動作平滑化處理（EMA 低通濾波）
            if prev_ctrl is None:
                prev_ctrl = target_ctrl
            else:
                smoothing_factor = 0.78  
                target_ctrl = prev_ctrl + smoothing_factor * (target_ctrl - prev_ctrl)
            
            prev_ctrl = target_ctrl
            data.ctrl[:num_actuators] = target_ctrl

            if episode_step % 60 == 0:
                print(f"Loop Step {episode_step:03d} | 執行中角度(rad): {np.round(target_ctrl, 2)}")

            # 7. 推進物理模擬
            for _ in range(10):
                mujoco.mj_step(model, data)

            viewer.sync()
            episode_step += 1

            elapsed = time.time() - step_start
            if elapsed < 0.033:
                time.sleep(0.033 - elapsed)

if __name__ == "__main__":
    main()