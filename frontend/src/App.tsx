import { useState } from 'react'

function App() {
  const [count, setCount] = useState(0)

  return (
    <div className="min-h-screen bg-gray-50 dark:bg-gray-900">
      <div className="container mx-auto px-4 py-16">
        <header className="text-center mb-12">
          <h1 className="text-5xl font-bold text-gray-900 dark:text-white mb-4">
            Codin-Cool
          </h1>
          <p className="text-xl text-gray-600 dark:text-gray-300">
            AI-Powered Code Review for GitHub Pull Requests
          </p>
        </header>

        <main className="max-w-4xl mx-auto">
          <div className="bg-white dark:bg-gray-800 rounded-lg shadow-lg p-8 mb-8">
            <h2 className="text-3xl font-semibold text-gray-900 dark:text-white mb-6">
              How It Works
            </h2>
            <ol className="space-y-4 text-left">
              <li className="flex items-start">
                <span className="flex-shrink-0 w-8 h-8 bg-blue-500 text-white rounded-full flex items-center justify-center font-semibold mr-3">
                  1
                </span>
                <div>
                  <h3 className="font-semibold text-gray-900 dark:text-white">
                    Install the GitHub App
                  </h3>
                  <p className="text-gray-600 dark:text-gray-300">
                    Connect Codin-Cool to your repository
                  </p>
                </div>
              </li>
              <li className="flex items-start">
                <span className="flex-shrink-0 w-8 h-8 bg-blue-500 text-white rounded-full flex items-center justify-center font-semibold mr-3">
                  2
                </span>
                <div>
                  <h3 className="font-semibold text-gray-900 dark:text-white">
                    Open a Pull Request
                  </h3>
                  <p className="text-gray-600 dark:text-gray-300">
                    Create or update a PR in your connected repo
                  </p>
                </div>
              </li>
              <li className="flex items-start">
                <span className="flex-shrink-0 w-8 h-8 bg-blue-500 text-white rounded-full flex items-center justify-center font-semibold mr-3">
                  3
                </span>
                <div>
                  <h3 className="font-semibold text-gray-900 dark:text-white">
                    Get AI-Powered Reviews
                  </h3>
                  <p className="text-gray-600 dark:text-gray-300">
                    Receive automated inline comments and email notifications
                  </p>
                </div>
              </li>
            </ol>
          </div>

          <div className="text-center">
            <button
              onClick={() => setCount(count + 1)}
              className="bg-blue-500 hover:bg-blue-600 text-white font-semibold py-3 px-8 rounded-lg transition-colors"
            >
              Install GitHub App
            </button>
            <p className="mt-4 text-gray-600 dark:text-gray-400">
              Click count: {count}
            </p>
          </div>
        </main>
      </div>
    </div>
  )
}

export default App
