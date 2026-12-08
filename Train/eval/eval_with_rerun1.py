from pathlib import Path
import time
import torch
import gymnasium as gym
import numpy as np

import gym_pusht
from lerobot.policies.act.modeling_act import ACTPolicy
from lerobot.policies import make_pre_post_processors

def build_eval_blueprint():
    import rerun as rr
    import rerun.blueprint as rrb

    return rrb.Blueprint(
        rrb.Vertical(
            rrb.Horizontal(
                rrb.Spatial2DView(origin="observation.image", name="Environment View"),
                rrb.TimeSeriesView(
                    origin="action",
                    name="Actions",
                    overrides={"action": rr.SeriesLines(names=["action_0", "action_1"])}
                ),
            ),
            rrb.TimeSeriesView(origin="reward", name="Reward"),
        )
    )

def main():
    import rerun as rr
    rr.init("lerobot_act_pusht_eval", spawn=True)
    rr.send_blueprint(build_eval_blueprint())

    checkpoint_path = Path("/Users/samshum/Library/Mobile Documents/com~apple~CloudDocs/VTC/IT114124/Semester4/ITE4116M/LeRobotArm/outputs/train/my_pusht_experiment_augmented/checkpoints/last/pretrained_model")
    device = torch.device("mps")

    print(f"正在載入本地模型: {checkpoint_path}")
    policy = ACTPolicy.from_pretrained(checkpoint_path)
    policy.to(device)
    policy.eval()
    print("本地模型載入成功！")

    # 建立官方的預處理與後處理管線，並透過 preprocessor_overrides 將內部裝置強制指定為 mps
    preprocessor, postprocessor = make_pre_post_processors(
        policy_cfg=policy.config,
        pretrained_path=checkpoint_path,
        preprocessor_overrides={"device_processor": {"device": str(device)}},
    )

    env = gym.make("gym_pusht/PushT", render_mode="rgb_array")
    n_episodes = 20
    all_rewards = []

    print("開始執行模擬測試...")

    for ep in range(n_episodes):
        observation, info = env.reset()
        policy.reset()
        preprocessor.reset()
        postprocessor.reset()
        
        done = False
        step = 0
        start_time = time.time()
        episode_reward = 0.0
        
        while not done:
            rr.set_time("frame_index", sequence=step)
            rr.set_time("timestamp", timestamp=time.time() - start_time)
            
            img = env.unwrapped.render()
            if img is None:
                break
                
            try:
                # 調整影像維度並轉為 Tensor [C, H, W]，數值範圍 [0, 1]
                img_tensor = torch.from_numpy(img).permute(2, 0, 1).float() / 255.0
                
                if isinstance(observation, dict):
                    obs_array = observation.get("agent_pos", np.zeros(2, dtype=np.float32))
                else:
                    obs_array = np.array(observation, dtype=np.float32)
                    
                if obs_array.shape[-1] > 2:
                    obs_array = obs_array[..., :2]

                # 準備符合 LeRobot 規範的 batch 字典
                batch = {
                    "observation.image": img_tensor.unsqueeze(0).to(device),
                    "observation.state": torch.from_numpy(obs_array).float().unsqueeze(0).to(device)
                }
                
                # 套用前處理管線
                processed_batch = preprocessor(batch)

                with torch.no_grad():
                    action = policy.select_action(processed_batch)
                
                # 套用後處理管線將動作還原為真實環境尺度
                action = postprocessor(action)
                
                action_np = action.squeeze(0).cpu().numpy()
                if action_np.ndim > 1:
                    action_np = action_np[0]
                    
                rr.log("observation.image", rr.Image(img))
                rr.log("action", rr.Scalars(action_np))
                
                # 執行環境動作
                observation, reward, terminated, truncated, info = env.step(action_np)
                
                episode_reward += float(reward)
                rr.log("reward", rr.Scalars(float(reward)))
                
                done = terminated or truncated
                step += 1
                
                time.sleep(0.05)
                
            except Exception as e:
                print(f"在 Step {step} 發生錯誤: {e}")
                import traceback
                traceback.print_exc()
                break

        all_rewards.append(episode_reward)
        print(f"第 {ep + 1} 回合結束，累積獎勵: {episode_reward}")

    env.close()
    avg_reward = np.mean(all_rewards) if all_rewards else 0.0
    print(f"測試完成！平均獎勵: {avg_reward}")

if __name__ == "__main__":
    main()