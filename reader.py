def read_data():
    with open("data.txt") as f:
        return f.read()


if __name__ == "__main__":
    print(read_data())