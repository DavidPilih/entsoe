prices = [30,80,50,60,10,30,40,20]
num_of_units = 3
future = [0, 0, 0, 0]
choices = []

for i in range(len(prices)):
    t = len(prices) - i - 1
    curr_price = prices[t]
    new_future = [0, 0, 0, 0]
    chosen = [0, 0, 0, 0]

    for s in range(num_of_units + 1):   # s = koliko enot imaš zdaj
        best, best_state = future[s], s            # čakaj
        if s > 0:                                  # prodaj
            value = curr_price + future[s - 1]
            if value > best:
                best, best_state = value, s - 1
        if s < num_of_units:                       # kupi
            value = -curr_price + future[s + 1]
            if value > best:
                best, best_state = value, s + 1
        new_future[s] = best
        chosen[s] = best_state

    future = new_future
    choices.append(chosen)
    print("korak", i+1, "t", t+1, "cena", curr_price, "future", future, "chosen", chosen)

choices.reverse()