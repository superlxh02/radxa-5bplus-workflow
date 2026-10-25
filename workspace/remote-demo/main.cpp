#include <iostream>
#include <numeric>
#include <vector>

int main() {
    const std::vector<int> values{10, 12, 20};
    const auto sum = std::accumulate(values.begin(), values.end(), 0);
    if (sum != 42) {
        return 1;
    }
    std::cout << "RKDEV_OK sum=" << sum << '\n';
    return 0;
}
