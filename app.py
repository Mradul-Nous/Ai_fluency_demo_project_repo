def divide(a, b):
    try:
        return a / b
    except ZeroDivisionError:
        return "Error: Division by zero is not allowed."

def main():
    print(divide(10, 0))

if __name__ == "__main__":
    main()
