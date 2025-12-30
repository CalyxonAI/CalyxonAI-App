# x = [1, 2, 3]
# y = x
# y.append(4)
# print(x)

import copy

# x = [[1, 2], [3, 4]]
# y = copy.deepcopy(x)

# y[0].append(99)
# print(x)  # [[1, 2], [3, 4]]
# print(y)

x = [[1, 2]] * 3
print(x)

x[1].append(3)
print(x)

x[2][0] = 9
print(x)

import scipy

print(scipy.stats.norm.cdf(2))    # To print the cumulative distribution function



