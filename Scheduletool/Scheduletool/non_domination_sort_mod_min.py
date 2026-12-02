import numpy as np


def non_domination_sort_mod_min(x, M, V):
    """
    非支配排序与拥挤度计算（NSGA-II核心步骤）

    参数:
        x (np.ndarray): 输入矩阵，形状为(N, M + V + ?)，N为种群数量，前V列为决策变量，随后M列为目标函数值
        M (int): 目标函数数量
        V (int): 决策变量数量

    返回:
        np.ndarray: 排序后的矩阵，添加了前沿编号和拥挤度距离列
    """
    N = x.shape[0]
    x = np.hstack((x, np.zeros((N, 2))))  # 添加前沿编号和拥挤度列
    # Equal objective vectors have the same rank, but may represent different
    # routes. Rank unique vectors in NumPy and retain every decision row.
    objectives, inverse = np.unique(x[:, V:V + M], axis=0, return_inverse=True)
    if not np.isfinite(objectives).all():
        raise ValueError('目标函数含无效数值，请检查输入参数')
    dominates = np.all(objectives[:, None, :] <= objectives[None, :, :], axis=2) & np.any(
        objectives[:, None, :] < objectives[None, :, :], axis=2)
    counts = dominates.sum(axis=0)
    ranks = np.zeros(len(objectives), dtype=int)
    rank = 1
    while np.any(ranks == 0):
        front = np.flatnonzero((counts == 0) & (ranks == 0))
        ranks[front] = rank
        counts -= dominates[front].sum(axis=0)
        rank += 1
    x[:, V + M] = ranks[inverse]
    fronts = [np.flatnonzero(x[:, V + M] == r).tolist() for r in range(1, rank)] + [[]]

    # 按前沿编号排序
    sorted_indices = np.argsort(x[:, V + M])
    sorted_pop = x[sorted_indices]

    # ------------------------- 拥挤度计算 -------------------------
    current_index = 0
    for front in fronts[:-1]:  # 最后一层是空列表
        if not front:
            break

        # 提取当前前沿个体
        front_size = len(front)
        front_pop = sorted_pop[current_index:current_index + front_size]

        # 初始化拥挤度 ###需不需要加这么多行
        front_pop = np.hstack((front_pop, np.zeros((front_size, M ))))

        # 对每个目标计算拥挤度
        for obj_idx in range(M):
            # 按目标值排序
            sorted_obj_indices = np.argsort(front_pop[:, V + obj_idx])
            sorted_front = front_pop[sorted_obj_indices]

            # 获取最大最小值
            f_min = sorted_front[0, V + obj_idx]
            f_max = sorted_front[-1, V + obj_idx]

            # 边界个体拥挤度设为无穷大
            front_pop[sorted_obj_indices[0], V + M + 2 + obj_idx] = np.inf
            front_pop[sorted_obj_indices[-1], V + M + 2 + obj_idx] = np.inf

            # 计算中间个体的拥挤度
            if f_max != f_min:#在支配情况下更新每个解的距离
                for j in range(1, front_size - 1):#[1,front_size - 2]
                    next_val = sorted_front[j + 1, V + obj_idx]
                    prev_val = sorted_front[j - 1, V + obj_idx]
                    front_pop[sorted_obj_indices[j], V + M + 2 + obj_idx] = \
                        (next_val - prev_val) / (f_max - f_min)
            else:
                for j in range(1, front_size - 1):
                    front_pop[sorted_obj_indices[j], V + M + 2 + obj_idx] = 0

        # 总拥挤度为各目标拥挤度之和
        front_pop[:, V + M + 1] = np.sum(
            front_pop[:, V + M + 2: V + M + 2+ M], axis=1
        )

        # 更新排序后的种群
        sorted_pop[current_index:current_index + front_size,:] = front_pop[:, :V + M + 2]
        current_index += front_size

    return sorted_pop


# # 测试用例
# if __name__ == "__main__":
#     # 生成测试数据（3个个体，2个目标）
#     x = np.array([
#         [1.0, 2.0, 0.5, 1.5],  # 变量1,变量2,目标1,目标2
#         [0.8, 1.5, 0.6, 1.2],
#         [1.2, 2.5, 0.4, 2.0]
#     ])
#     M = 2  # 目标数量
#     V = 2  # 变量数量
#
#     sorted_pop = non_domination_sort_mod_min(x, M, V)
#     print("排序后的种群矩阵:")
#     print(sorted_pop)
