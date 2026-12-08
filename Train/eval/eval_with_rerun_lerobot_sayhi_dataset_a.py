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
    checkpoint_path = Path("/Users/samshum/Library/Mobile Documents/com~apple~CloudDocs/VTC/IT114124/Semester4/ITE4116M/LeRobotArm/outputs/train/lerobot_sayhi_pose_a/shake/act/checkpoints/last/pretrained_model")
    scene_path = Path("/Users/samshum/Library/Mobile Documents/com~apple~CloudDocs/VTC/IT114124/Semester4/ITE4116M/LeRobotArm/SO-ARM100/Simulation/SO101/scene.xml")

    print(f"正在載入 ACT 模型: {checkpoint_path}")
    policy = ACTPolicy.from_pretrained(checkpoint_path)
    policy.to(device)
    policy.eval()

    # 初始化前後處理器
    preprocessor, postprocessor = make_pre_post_processors(
        policy_cfg=policy.config,
        pretrained_path=checkpoint_path,
        preprocessor_overrides={"device_processor": {"device": str(device)}},
    )

    print(f"正在載入 MuJoCo 場景: {scene_path}")
    model = mujoco.MjModel.from_xml_path(str(scene_path))
    data = mujoco.MjData(model)

    policy.reset()
    preprocessor.reset()
    postprocessor.reset()

    # 建立渲染器以捕捉模擬器畫面給模型推理
    renderer = mujoco.Renderer(model, height=480, width=640)

    print("啟動 MuJoCo 互動視窗與模型控制迴圈...")
    
    captured_img_saved = False

    # 使用 launch_passive 允許我們在主迴圈中自訂推理與控制邏輯
    with mujoco.viewer.launch_passive(model, data) as viewer:
        step_count = 0
        while viewer.is_running():
            step_start = time.time()

            # 1. 抓取固定相機視角畫面（此處預設相機名稱為 "front"，若你的 xml 中叫其他名字請自行修改）
            try:
                renderer.update_scene(data, camera="front")
            except Exception:
                # 若找不到指定相機則退回預設視角並印出提示
                renderer.update_scene(data)
                if step_count == 0:
                    print("【注意】找不到名為 'front' 的相機，已改用預設視角。請確認 scene.xml 中的相機名稱！")

            img = renderer.render()  # 產出 (H, W, 3) 

            # 第一次執行時自動存一張圖下來，供你檢查相機畫面是否正確
            if not captured_img_saved:
                Image.fromarray(img).save("mujoco_captured_view.png")
                print("【提示】已自動儲存當前相機視角畫面至 mujoco_captured_view.png，請檢查是否與資料集相機視角一致！")
                captured_img_saved = True

            img_tensor = torch.from_numpy(img).permute(2, 0, 1).float() / 255.0

            # 2. 取得當前機械臂關節狀態 (將 MuJoCo 的弧度轉為角度傳給模型)
            current_qpos_rad = data.qpos[:model.nu].astype(np.float32)
            current_state_deg = np.rad2deg(current_qpos_rad)
            state_tensor = torch.from_numpy(current_state_deg).float()

            batch = {
                "observation.images.front": img_tensor.unsqueeze(0).to(device),
                "observation.state": state_tensor.unsqueeze(0).to(device),
            }

            # 3. 模型推理 (Policy Forward)
            with torch.no_grad():
                processed_batch = preprocessor(batch)
                action = policy.select_action(processed_batch)
                action = postprocessor(action)

            action_np = action.squeeze(0).cpu().numpy()
            if action_np.ndim > 1:
                action_np = action_np[0]

            # 4. 單位轉換：若模型輸出為角度 (Degrees)，轉為弧度 (Radians) 餵給 MuJoCo
            if np.max(np.abs(action_np)) > 3.5:
                target_ctrl = np.deg2rad(action_np)
            else:
                target_ctrl = action_np

            # 5. 將預測的動作寫入 MuJoCo 控制器
            num_actuators = min(len(target_ctrl), model.nu)
            data.ctrl[:num_actuators] = target_ctrl[:num_actuators]

            # 每 30 步印出一次數值確認
            if step_count % 30 == 0:
                print(f"Step {step_count:04d} | 預測角度(deg): {np.round(action_np, 1)}")

            # 6. 推進物理模擬（多跑幾步讓馬達有時間平滑移動到位）
            for _ in range(10):
                mujoco.mj_step(model, data)

            viewer.sync()
            step_count += 1

            # 維持穩定幀率
            elapsed = time.time() - step_start
            if elapsed < 0.033:
                time.sleep(0.033 - elapsed)

if __name__ == "__main__":
    main()