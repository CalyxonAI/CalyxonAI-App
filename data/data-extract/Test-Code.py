# # x = [1, 2, 3]
# # y = x
# # y.append(4)
# # print(x)

# import copy

# # x = [[1, 2], [3, 4]]
# # y = copy.deepcopy(x)

# # y[0].append(99)
# # print(x)  # [[1, 2], [3, 4]]
# # print(y)

# x = [[1, 2]] * 3
# print(x)

# x[1].append(3)
# print(x)

# x[2][0] = 9
# print(x)

# import scipy

# print(scipy.stats.norm.cdf(2))    # To print the cumulative distribution function

# python - << 'PY'
import json
path = r"c:\Sukhendu\UPWORK-WORK\Fiverr-CAM-Python\New_Project-WEB3\App\data\data-extract\Data\events_enriched.jsonl"
with open(path, "r", encoding="utf-8") as f:
    for i, line in enumerate(f, 1):
        line = line.rstrip("\n")
        if not line.strip():
            continue
        try:
            json.loads(line)
        except Exception as e:
            print("BAD LINE:", i)
            print("ERROR:", e)
            print("START:", line[:300])
            print("...END:", line[-300:])
            break
        else:
            print("All lines valid JSON.")




